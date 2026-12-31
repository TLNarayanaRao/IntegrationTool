"""AI Build project insights, computed deterministically from a MINA project.

* ``explain_project``      plain-English explanation of an existing project (tasks, triggers, steps, branches, errors)
* ``acceptance_criteria``  requirement → acceptance criteria, each traced to the activities and tests that cover it
* ``impact_analysis``      what reads or writes a field: mappings, conditions, schemas, SQL and tests
* ``estimate``             runs per day, connector calls and typical / worst-case latency per starter task
* ``fix_suggestions``      likely causes and fixes for a failed run, from its fault text and log entries
* ``design_document``      a Markdown design document that combines all of the above

Nothing here calls a model, and every output is built from a credential-scrubbed, redacted copy of the
project: property values, connection settings and literal secrets never appear in an insight.
"""
from __future__ import annotations

import json
import re
from collections import deque
from datetime import datetime, timezone
from typing import Any

from .ai_activity_catalog import definition
from .ai_redaction import redact, redact_value

MAX_ACTIVITIES = 2000
STARTERS = {
    ('kafka', 'receive'), ('pubsub', 'subscribe'), ('ems', 'queue_receiver'), ('ems', 'topic_subscriber'),
    ('jms', 'receive_message'), ('amqp', 'receive'), ('basic', 'sqs_receive'), ('basic', 's3_event'),
    ('basic', 'cdc_receive'), ('basic', 'mllp_receive'), ('basic', 'email_receive'), ('basic', 'as2_receive'), ('sap', 'idoc_listener'),
    ('sap', 'rfc_bapi_listener'), ('http_listener', 'listen'), ('rest', 'receiver'), ('soap', 'service'), ('file', 'poll'),
    ('timer', 'schedule'),
}
FLOW_ONLY = {'start', 'end', 'log', 'call_task', 'catch', 'throw', 'rethrow', 'confirm', 'json', 'xml', 'mapper', 'timer',
             'http_response', 'assign', 'script_transform', 'transform', 'ai_transform', 'flat', 'avro'}
# Typical latency of one call in milliseconds, used only for the order-of-magnitude estimate.
TYPICAL_MS = {'http': 150, 'rest': 150, 'soap': 250, 'jdbc': 40, 'snowflake': 600, 'kafka': 15, 'pubsub': 40, 'ems': 15,
              'jms': 15, 'amqp': 15, 'sftp': 400, 'ftp': 400, 'file': 5, 'sap': 300, 'excel': 50, 'basic': 120,
              'mapper': 2, 'json': 1, 'xml': 2, 'log': 1, 'transform': 2, 'script_transform': 5}
DEFAULT_TIMEOUT_MS = 30000


def _text(value) -> str:
    return redact(str(value)) if value is not None else ''


def _clean_project(project: dict) -> dict:
    from .ai_autonomy import scrub_credentials
    if not isinstance(project, dict):
        raise ValueError('Send a MINA project with a tasks list.')
    tasks = project.get('tasks')
    if not isinstance(tasks, list) and isinstance(project.get('process'), dict):
        project = {**project, 'tasks': [{'id': 'main', 'name': 'Main', **project['process']}]}
    if not isinstance(project.get('tasks'), list):
        raise ValueError('Send a MINA project with a tasks list.')
    if sum(len(t.get('activities') or []) for t in project['tasks'] if isinstance(t, dict)) > MAX_ACTIVITIES:
        raise ValueError(f'The project has more than {MAX_ACTIVITIES} activities; explain one task at a time.')
    # The content of project files is never sent to a model.
    return redact_value(scrub_credentials({key: value for key, value in project.items() if key != 'files'}))


def _tasks(project: dict) -> list[dict]:
    return [t for t in project.get('tasks') or [] if isinstance(t, dict)]


def _activities(task: dict) -> list[dict]:
    return [a for a in task.get('activities') or [] if isinstance(a, dict)]


def _pair(activity: dict) -> tuple[str, str]:
    return str(activity.get('type') or ''), str((activity.get('config') or {}).get('operation') or '')


def _label(activity: dict) -> str:
    kind, operation = _pair(activity)
    row = definition(kind, operation)
    if row:
        return row['label']
    return {'start': 'Start', 'end': 'End', 'log': 'Log', 'call_task': 'Call Sub Task', 'catch': 'Catch', 'throw': 'Throw',
            'rethrow': 'Rethrow', 'confirm': 'Confirm delivery', 'mapper': 'Mapper', 'timer': 'Scheduler',
            'http_response': 'HTTP Send Response', 'json': 'JSON', 'xml': 'XML'}.get(kind, kind or 'Activity')


def _name(activity: dict) -> str:
    return str(activity.get('name') or activity.get('id') or 'activity')


def _url(value: str) -> str:
    """A URL without user information or query string (which may carry keys)."""
    value = _text(value)
    return re.sub(r'\?.*$', '', value)


def _sql_table(sql: str) -> str:
    match = re.search(r'\b(?:from|into|update|merge\s+into)\s+([\w.$"\[\]]+)', str(sql or ''), re.I)
    return match[1] if match else ''


# ---------------------------------------------------------------------------
# Cron

def _cron_field(field: str, low: int, high: int) -> set[int] | None:
    values: set[int] = set()
    for part in field.split(','):
        step = 1
        if '/' in part:
            part, raw = part.split('/', 1)
            if not raw.isdigit() or int(raw) < 1:
                return None
            step = int(raw)
        if part in ('*', ''):
            start, end = low, high
        elif '-' in part:
            first, last = part.split('-', 1)
            if not (first.isdigit() and last.isdigit()):
                return None
            start, end = int(first), int(last)
        elif part.isdigit():
            start = end = int(part)
            if step > 1:
                end = high
        else:
            return None
        if start < low or end > high or start > end:
            return None
        values.update(range(start, end + 1, step))
    return values


def runs_per_day(cron: str) -> int | None:
    """Number of times a five-field cron fires on a typical day (day-of-month and month fields ignored)."""
    parts = str(cron or '').split()
    if len(parts) != 5:
        return None
    minutes, hours = _cron_field(parts[0], 0, 59), _cron_field(parts[1], 0, 23)
    days = _cron_field(parts[4].replace('7', '0'), 0, 6)
    if minutes is None or hours is None or days is None:
        return None
    per_day = len(minutes) * len(hours)
    if parts[2] != '*':
        return max(1, round(per_day * 12 / 365))  # a few days a month
    return round(per_day * len(days) / 7) if len(days) < 7 else per_day


def _schedule_text(config: dict) -> str:
    from .ai_language import describe_cron
    if str(config.get('scheduleMode') or '').lower() == 'cron' and config.get('cronExpression'):
        return describe_cron(str(config['cronExpression'])) + f' (cron {config["cronExpression"]})'
    if config.get('repeatEnabled') and config.get('interval'):
        return f'every {config["interval"]} {config.get("unit") or "seconds"}'
    if config.get('scheduledDateTime'):
        return f'once at {config["scheduledDateTime"]}'
    return 'when run manually'


# ---------------------------------------------------------------------------
# Explain

def _detail(activity: dict) -> str:
    cfg = activity.get('config') or {}
    kind, operation = _pair(activity)
    bits = []
    for key, label in (('topic', 'topic'), ('queue', 'queue'), ('queueName', 'queue'), ('destination', 'destination'),
                       ('subscription', 'subscription'), ('bucket', 'bucket'), ('objectKey', 'object'), ('collection', 'collection'),
                       ('index', 'index'), ('functionName', 'function'), ('idocType', 'IDoc type')):
        if cfg.get(key) and isinstance(cfg[key], (str, int)):
            bits.append(f'{label} {_text(cfg[key])}')
    for key in ('path', 'remotePath', 'filePath'):
        if cfg.get(key) and isinstance(cfg[key], str) and kind not in ('http_listener', 'rest', 'soap'):
            bits.append(f'path {_text(cfg[key])}')
            break
    if kind in ('http_listener', 'rest', 'soap') and operation in ('listen', 'receiver', 'service'):
        if cfg.get('operationId') and not cfg.get('path'):
            # A contract-bound receiver names an OpenAPI operation; explain_project fills in
            # its method and path when the contract is in the project.
            bits.append(f'operation {_text(cfg["operationId"])}')
        else:
            bits.append(f'{str(cfg.get("method") or cfg.get("methods") or "POST").split(",")[0]} {_text(cfg.get("path") or "/")}')
    elif cfg.get('url') and isinstance(cfg['url'], str):
        bits.append(f'{str(cfg.get("method") or "").upper()} {_url(cfg["url"])}'.strip())
    if kind in ('jdbc', 'snowflake') and cfg.get('sql'):
        table = _sql_table(cfg['sql'])
        bits.append(f'table {table}' if table else 'SQL from a property' if '${' in str(cfg['sql']) else 'custom SQL')
    if kind == 'timer':
        bits.append(_schedule_text(cfg))
    if kind == 'basic' and operation == 'email_send' and cfg.get('to'):
        bits.append(f'to {_text(cfg["to"])}')
    if kind == 'call_task' and (cfg.get('taskName') or cfg.get('task') or cfg.get('taskId')):
        bits.append(f'task {_text(cfg.get("taskName") or cfg.get("task") or cfg.get("taskId"))}')
    return ', '.join(bits)


def _retry(activity: dict) -> str:
    advanced = (activity.get('config') or {}).get('advanced') or {}
    if not isinstance(advanced, dict) or not advanced.get('retryEnabled'):
        return ''
    count, interval = advanced.get('retryCount', 3), advanced.get('retryIntervalSeconds', 5)
    backoff = ' with exponential backoff' if str(advanced.get('retryBackoff') or '').lower() == 'exponential' else ''
    faults = advanced.get('retryFaultTypes')
    on = f' on {", ".join(map(str, faults))}' if isinstance(faults, list) and faults else ''
    return f'retries up to {count} times every {interval} s{backoff}{on}'


def _walk(by_id, outgoing, roots, seen):
    ordered, queue = [], deque(roots)
    while queue:
        current = queue.popleft()
        if current in seen or current not in by_id:
            continue
        seen.add(current)
        ordered.append(by_id[current])
        queue.extend(outgoing.get(current, []))
    return ordered


def _order(task: dict) -> tuple[list[dict], list[dict]]:
    """(main path in flow order, activities on the fault path that starts at a Catch)."""
    activities = _activities(task)
    by_id = {a.get('id'): a for a in activities}
    targets = {t.get('target') for t in task.get('transitions') or [] if isinstance(t, dict)}
    outgoing: dict[Any, list] = {}
    for transition in task.get('transitions') or []:
        if isinstance(transition, dict) and transition.get('type') != 'error':
            outgoing.setdefault(transition.get('source'), []).append(transition.get('target'))
    seen: set = set()
    main = _walk(by_id, outgoing, [a.get('id') for a in activities if a.get('id') not in targets and a.get('type') != 'catch'], seen)
    fault = _walk(by_id, outgoing, [a.get('id') for a in activities if a.get('type') == 'catch'], seen)
    main.extend(a for a in activities if a.get('id') not in seen)
    return main, fault


def _callers(project: dict) -> dict[str, list[str]]:
    callers: dict[str, list[str]] = {}
    names = {str(t.get('id')): str(t.get('name')) for t in _tasks(project)}
    for task in _tasks(project):
        for activity in _activities(task):
            if activity.get('type') != 'call_task':
                continue
            cfg = activity.get('config') or {}
            target = str(cfg.get('taskId') or cfg.get('task') or cfg.get('taskName') or cfg.get('subtask') or '')
            target = names.get(target, target)
            if target:
                callers.setdefault(target, []).append(str(task.get('name')))
    return callers


def _trigger(task: dict, callers: dict) -> str:
    for activity in _activities(task):
        pair = _pair(activity)
        if pair in STARTERS or activity.get('type') == 'timer':
            detail = _detail(activity)
            if activity.get('type') == 'timer':
                return 'Runs ' + _schedule_text(activity.get('config') or {}) + '.'
            return f'Starts when {_label(activity)} receives a message' + (f' ({detail})' if detail else '') + '.'
    names = callers.get(str(task.get('name'))) or []
    if names:
        return 'Called by ' + ', '.join(sorted(set(names))) + '.'
    return 'Starts manually or when called.'


def _step(activity: dict, task_names: dict) -> str:
    detail = _detail(activity)
    if activity.get('type') == 'call_task':
        cfg = activity.get('config') or {}
        callee = str(cfg.get('taskId') or cfg.get('task') or cfg.get('taskName') or cfg.get('subtask') or '')
        detail = f'runs task {task_names.get(callee, callee)}' if callee else detail
    retry = _retry(activity)
    line = f'{_label(activity)} “{_name(activity)}”' + (f': {detail}' if detail else '')
    return line + (f'; {retry}' if retry else '') + '.'


def explain_task(task: dict, callers: dict, task_names: dict | None = None) -> dict:
    steps, branches, errors, systems = [], [], [], []
    task_names = task_names or {}
    by_id = {a.get('id'): a for a in _activities(task)}
    main, fault = _order(task)
    for activity in main:
        kind = activity.get('type')
        if kind in ('start', 'end', 'catch'):
            continue
        steps.append(_step(activity, task_names))
        if kind not in FLOW_ONLY:
            systems.append(_label(activity))
    for activity in fault:
        kind = activity.get('type')
        if kind == 'catch':
            cfg = activity.get('config') or {}
            faults = cfg.get('faultTypes') or cfg.get('errorTypes')
            errors.append(f'{_name(activity)} catches ' + (', '.join(map(str, faults)) if isinstance(faults, list) and faults
                                                            else 'any fault') + '.')
        elif kind not in ('end',):
            errors.append('On a fault: ' + _step(activity, task_names))
            if kind not in FLOW_ONLY:
                systems.append(_label(activity))
    for transition in task.get('transitions') or []:
        if not isinstance(transition, dict):
            continue
        source, target = by_id.get(transition.get('source')), by_id.get(transition.get('target'))
        if not source or not target:
            continue
        kind = transition.get('type') or 'success'
        if kind == 'success_condition' and transition.get('condition'):
            branches.append(f'If {_text(transition["condition"])}: {_name(source)} → {_name(target)}.')
        elif kind == 'success_no_match':
            branches.append(f'Otherwise: {_name(source)} → {_name(target)}.')
        elif kind == 'error':
            errors.append(f'A fault in {_name(source)} goes to {_name(target)}.')
    for activity in _activities(task):
        if activity.get('type') in ('throw', 'rethrow'):
            errors.append(f'{_name(activity)} {"rethrows the fault to the caller" if activity["type"] == "rethrow" else "raises a fault"}.')
    return {'name': str(task.get('name') or task.get('id')), 'kind': task.get('kind', 'starter'),
            'trigger': _trigger(task, callers), 'steps': steps, 'branches': branches, 'errorHandling': list(dict.fromkeys(errors)),
            'systems': list(dict.fromkeys(systems))}


def _referenced_properties(project: dict) -> list[str]:
    text = json.dumps([project.get('tasks'), project.get('resources')], default=str)
    return sorted(set(re.findall(r'\$\{properties\.([\w.-]+)\}', text)))


_HTTP_METHODS = ('get', 'put', 'post', 'delete', 'patch', 'head', 'options')


def _openapi_operations(document) -> dict:
    """operationId -> (METHOD, path) from an OpenAPI/Swagger document given as a dict, JSON or YAML text."""
    if isinstance(document, str) and document.strip():
        try:
            document = json.loads(document)
        except ValueError:
            try:
                import yaml
                document = yaml.safe_load(document)
            except Exception:
                return {}
    paths = document.get('paths') if isinstance(document, dict) else None
    found = {}
    for path, item in (paths.items() if isinstance(paths, dict) else ()):
        for method, operation in (item.items() if isinstance(item, dict) else ()):
            if method.lower() in _HTTP_METHODS and isinstance(operation, dict) and operation.get('operationId'):
                found.setdefault(str(operation['operationId']), (method.upper(), str(path)))
    return found


def _resolve_contract_operations(project: dict) -> None:
    """Give contract-bound REST receivers the method and path of their OpenAPI operation."""
    contracts = {}
    for resource in project.get('resources') or []:
        if isinstance(resource, dict) and isinstance(resource.get('config'), dict):
            document = resource['config'].get('openApiDocument')
            if document:
                contracts[str(resource.get('id'))] = _openapi_operations(document)
    if not contracts:
        return
    for task in _tasks(project):
        for activity in _activities(task):
            cfg = activity.get('config')
            if not isinstance(cfg, dict) or not cfg.get('operationId') or cfg.get('path'):
                continue
            match = contracts.get(str(cfg.get('resourceId')), {}).get(str(cfg['operationId']))
            if match:
                cfg['method'], cfg['path'] = match


def explain_project(project: dict) -> dict:
    """A plain-English explanation of the project, generated without a model."""
    clean = _clean_project(project)
    _resolve_contract_operations(clean)
    callers = _callers(clean)
    names = {str(t.get('id')): str(t.get('name')) for t in _tasks(clean)}
    tasks = [explain_task(task, callers, names) for task in _tasks(clean)]
    starters = [t for t in tasks if not t['trigger'].startswith(('Called by', 'Starts manually'))]
    systems = list(dict.fromkeys(s for t in tasks for s in t['systems']))
    name = _text(clean.get('name') or 'This project')
    summary = (f'{name} has {len(tasks)} task{"s" if len(tasks) != 1 else ""}. ' +
               (' '.join(f'{t["name"]} {t["trigger"][0].lower()}{t["trigger"][1:]}' for t in starters[:3]) + ' ' if starters else
                'No task has an event or schedule starter, so it runs manually. ') +
               (f'It uses {", ".join(systems[:8])}.' if systems else 'It uses no external connector.'))
    suites = clean.get('test_suites') or {}
    tests = {name: len(suite.get('cases') or []) for name, suite in suites.items() if isinstance(suite, dict)}
    resources = [{'name': _text(r.get('name') or r.get('id')), 'type': _text(r.get('type'))}
                 for r in clean.get('resources') or [] if isinstance(r, dict)]
    return {'summary': summary, 'tasks': tasks, 'connections': resources, 'properties': _referenced_properties(clean),
            'tests': tests, 'markdown': _explain_markdown(summary, tasks, resources, tests)}


def _explain_markdown(summary, tasks, resources, tests) -> str:
    lines = [summary, '']
    for task in tasks:
        lines += [f'### {task["name"]}', '', task['trigger'], '']
        lines += [f'{index}. {step}' for index, step in enumerate(task['steps'], 1)] or ['No processing steps.']
        if task['branches']:
            lines += ['', '**Branches**', *[f'- {line}' for line in task['branches']]]
        if task['errorHandling']:
            lines += ['', '**Error handling**', *[f'- {line}' for line in task['errorHandling']]]
        lines.append('')
    if resources:
        lines += ['**Connections**', *[f'- {r["name"]} ({r["type"]})' for r in resources], '']
    if tests:
        lines += ['**Test suites**', *[f'- {name}: {count} cases' for name, count in tests.items()], '']
    return '\n'.join(lines).strip() + '\n'


# ---------------------------------------------------------------------------
# Acceptance criteria and traceability

def _tested(project: dict) -> dict[tuple[str, str], list[str]]:
    """(task id or name, activity id) → names of test cases that mock or verify it."""
    tested: dict[tuple[str, str], list[str]] = {}
    for suite_name, suite in (project.get('test_suites') or {}).items():
        if not isinstance(suite, dict):
            continue
        for case in suite.get('cases') or []:
            if not isinstance(case, dict):
                continue
            for row in [*(case.get('mocks') or []), *(case.get('verify') or [])]:
                if isinstance(row, dict) and row.get('activity'):
                    tested.setdefault((str(row.get('task')), str(row['activity'])), []).append(
                        f'{suite_name} / {case.get("name") or "case"}')
    return tested


def _value_matcher(field: str):
    """Match a field name in values, ignoring references to other activities' outputs."""
    try:
        pattern = _field_pattern(field)
    except ValueError:
        return lambda text: False
    return lambda text: bool(pattern.search(re.sub(r'\$\{activities\.[^}]*\}', ' ', str(text))))


def _values(config):
    return [(path, text) for path, text in _strings(config) if not path.endswith('(key)')]


def _cases(project: dict, matcher) -> list[str]:
    names = []
    for suite_name, suite in (project.get('test_suites') or {}).items():
        for case in (suite.get('cases') or []) if isinstance(suite, dict) else []:
            if isinstance(case, dict) and any(matcher(path) or matcher(text) for path, text in _strings(
                    {k: case.get(k) for k in ('input', 'expected', 'assertions')})):
                names.append(f'{suite_name} / {case.get("name") or "case"}')
    return names


def _activity_refs(project, predicate):
    refs = []
    for task in _tasks(project):
        for activity in _activities(task):
            if predicate(task, activity):
                refs.append((task, activity))
    return refs


def acceptance_criteria(requirement: str, project: dict) -> dict:
    """Acceptance criteria derived from the requirement, each traced to design activities and tests."""
    from .ai_autonomy import SYSTEM_KINDS
    from .ai_language import understand
    clean = _clean_project(project)
    u = understand(requirement or '')
    tested = _tested(clean)
    criteria = []

    def add(identifier, text, refs, extra_cases=()):
        cases = list(extra_cases)
        for task, activity in refs:
            for key in ((str(task.get('id')), str(activity.get('id'))), (str(task.get('name')), str(activity.get('id')))):
                cases.extend(tested.get(key, []))
        activities = [f'{task.get("name")} / {_name(activity)}' for task, activity in refs]
        status = 'tested' if refs and cases else 'designed' if refs else 'missing'
        criteria.append({'id': identifier, 'criterion': text, 'status': status, 'activities': activities[:8],
                         'tests': list(dict.fromkeys(cases))[:8]})

    def system_refs(item, called_only=False):
        kinds = SYSTEM_KINDS.get(item['system'], {'http', 'rest', 'basic'})
        names = [str(v).lower() for v in (item.get('details') or {}).values() if isinstance(v, str) and len(v) >= 3]

        def match(task, activity):
            kind, operation = _pair(activity)
            if kind not in kinds or kind in FLOW_ONLY:
                return False
            if called_only and (kind, operation) in STARTERS:
                return False
            blob = json.dumps(activity.get('config') or {}, default=str).lower()
            return not names or any(name in blob for name in names) or kind != 'basic'
        return _activity_refs(clean, match)
    trigger = u.get('trigger') or {}
    if trigger.get('cron'):
        add('AC-schedule', f'Given the schedule {trigger.get("description", trigger["cron"])}, the flow starts on time.',
            _activity_refs(clean, lambda t, a: a.get('type') == 'timer' and
                           str((a.get('config') or {}).get('cronExpression')) == trigger['cron']))
    for index, item in enumerate(u.get('sources') or [], 1):
        details = ', '.join(f'{k} {v}' for k, v in (item.get('details') or {}).items() if k != 'action')
        add(f'AC-source-{index}', f'Records are read from {item["label"]}' + (f' ({details})' if details else '') + '.',
            system_refs(item))
    for index, item in enumerate(u.get('enrichment') or [], 1):
        add(f'AC-enrich-{index}', f'Each record is enriched from {item["label"]} before delivery.', system_refs(item, True))
    for index, rule in enumerate(u.get('rules') or [], 1):
        field = str(rule.get('field') or '')
        verb = 'Only records where' if rule.get('kind', 'filter') == 'filter' else 'Records are delivered only if'
        value = rule.get('value', '')
        shown = ', '.join(map(str, value)) if isinstance(value, list) else value
        matcher = _value_matcher(field)
        refs = [(t, {'id': tr.get('id'), 'name': f'condition {tr.get("condition")}'}) for t in _tasks(clean)
                for tr in t.get('transitions') or [] if isinstance(tr, dict) and matcher(str(tr.get('condition') or ''))]
        refs += _activity_refs(clean, lambda t, a, m=matcher: a.get('type') not in FLOW_ONLY - {'mapper', 'transform'} and
                               any(m(text) for _, text in _values(a.get('config') or {})))
        add(f'AC-rule-{index}', f'{verb} {field} {rule.get("op")} {shown}.'.replace('  ', ' '), refs,
            _cases(clean, matcher))
    for index, mapping in enumerate(u.get('mappings') or [], 1):
        target = str(mapping.get('target') or '')
        matcher = _value_matcher(target)
        add(f'AC-map-{index}', f'{mapping.get("source")} is delivered as {target}'
            + (f' ({mapping["transform"]})' if mapping.get('transform') else '') + '.',
            _activity_refs(clean, lambda t, a, m=matcher: a.get('type') in ('mapper', 'transform', 'ai_transform', 'script_transform')
                           and any(m(path) or m(text) for path, text in _strings(a.get('config') or {}))),
            _cases(clean, matcher))
    for index, item in enumerate(u.get('destinations') or [], 1):
        details = ', '.join(f'{k} {v}' for k, v in (item.get('details') or {}).items())
        add(f'AC-deliver-{index}', f'Records are delivered to {item["label"]}' + (f' ({details})' if details else '') + '.',
            system_refs(item, True))
    if u.get('retry'):
        retry = u['retry']
        add('AC-retry', f'Transient delivery faults are retried {retry.get("count")} times.',
            _activity_refs(clean, lambda t, a: bool(((a.get('config') or {}).get('advanced') or {}).get('retryEnabled'))))
    for action in u.get('onError') or []:
        add(f'AC-error-{action}', {'email': 'A failure sends an email notification.', 'dead_letter': 'A failed message goes to the dead-letter destination.',
                                   'alert': 'A failure raises an alert.', 'log': 'A failure is logged.'}.get(action, f'On failure: {action}.'),
            _activity_refs(clean, lambda t, a: a.get('type') in ('catch', 'log', 'basic', 'kafka', 'jms', 'amqp', 'ems', 'http', 'rest')
                           and any(a.get('id') in (tr.get('target'), tr.get('source')) for tr in t.get('transitions') or []
                                   if isinstance(tr, dict) and tr.get('type') == 'error')
                           or a.get('type') == 'catch'))
    totals = {status: sum(c['status'] == status for c in criteria) for status in ('tested', 'designed', 'missing')}
    return {'criteria': criteria, 'totals': totals,
            'summary': (f'{len(criteria)} acceptance criteria: {totals["tested"]} tested, {totals["designed"]} designed but '
                        f'untested, {totals["missing"]} missing.') if criteria else
            'The requirement names no source, destination, rule or schedule to trace.'}


# ---------------------------------------------------------------------------
# Change impact

def _field_pattern(field: str) -> re.Pattern:
    parts = [p for p in re.split(r'[./]', field.strip()) if p]
    if not parts or any(not re.fullmatch(r'[\w@$-]{1,120}', p) for p in parts):
        raise ValueError('Name a field such as customerId or customer.address.city.')
    dotted = r'[./]'.join(re.escape(p) for p in parts)
    return re.compile(rf'(?<![\w$@-]){dotted}(?![\w-])', re.I)


def _schema_paths(schema, prefix=''):
    if not isinstance(schema, dict):
        return
    for name, child in (schema.get('properties') or {}).items():
        path = f'{prefix}.{name}' if prefix else name
        yield path
        yield from _schema_paths(child, path)
        if isinstance(child, dict) and isinstance(child.get('items'), dict):
            yield from _schema_paths(child['items'], path + '[]')


def _strings(value, path=''):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _strings(child, f'{path}.{key}' if path else str(key))
            if isinstance(key, str):
                yield (f'{path}.{key}' if path else str(key)) + ' (key)', key
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _strings(child, f'{path}[{index}]')


def impact_analysis(project: dict, field: str) -> dict:
    """Where a field is read or written: what may break if it is renamed, removed or changes type."""
    clean = _clean_project(project)
    pattern = _field_pattern(field)
    rows = []
    for task in _tasks(clean):
        for activity in _activities(task):
            for path, text in _strings(activity.get('config') or {}):
                if pattern.search(text):
                    kind = ('mapping' if re.search(r'mapping|mappings|expression|inputMappings', path, re.I) else
                            'SQL' if path.endswith('sql') else 'condition' if 'condition' in path.lower() else 'setting')
                    rows.append({'task': task.get('name'), 'activity': _name(activity), 'kind': kind, 'where': path[:120],
                                 'text': _text(text)[:160]})
        for transition in task.get('transitions') or []:
            if isinstance(transition, dict) and pattern.search(str(transition.get('condition') or '')):
                rows.append({'task': task.get('name'), 'activity': f'transition {transition.get("id")}', 'kind': 'condition',
                             'where': 'condition', 'text': _text(transition['condition'])[:160]})
        for key in ('input_schema', 'output_schema'):
            for path in _schema_paths(task.get(key) or {}):
                if pattern.fullmatch(path.replace('[]', '')) or pattern.search(path.replace('[]', '')) and path.lower().endswith(field.lower()):
                    rows.append({'task': task.get('name'), 'activity': key.replace('_', ' '), 'kind': 'contract',
                                 'where': path, 'text': f'{key.split("_")[0]} field {path}'})
    for schema in clean.get('schemas') or []:
        if isinstance(schema, dict) and pattern.search(str(schema.get('content') or '')):
            rows.append({'task': None, 'activity': f'schema {schema.get("name")}', 'kind': 'contract', 'where': 'content',
                         'text': f'schema {schema.get("name")} declares the field'})
    tests = []
    for suite_name, suite in (clean.get('test_suites') or {}).items():
        for case in (suite.get('cases') or []) if isinstance(suite, dict) else []:
            if isinstance(case, dict) and pattern.search(json.dumps(case, default=str)):
                tests.append(f'{suite_name} / {case.get("name") or "case"}')
    tasks = sorted({str(r['task']) for r in rows if r['task']})
    kinds = sorted({r['kind'] for r in rows})
    risk = 'high' if any(r['kind'] in ('condition', 'SQL', 'contract') for r in rows) and len(rows) > 2 else 'medium' if rows else 'none'
    advice = []
    if any(r['kind'] == 'contract' for r in rows):
        advice.append('Update the task contracts and schemas together, then regenerate the sample inputs.')
    if any(r['kind'] == 'condition' for r in rows):
        advice.append('Conditions that read the field change routing or filtering: re-run the rule tests.')
    if any(r['kind'] == 'SQL' for r in rows):
        advice.append('SQL statements bind the field: update the column list and parameters together.')
    if tests:
        advice.append(f'Re-run {len(tests)} MYPYUnit case{"s" if len(tests) != 1 else ""} that use the field.')
    if not rows and not tests:
        advice.append('Nothing in the project reads or writes this field; changing it should not break the flow.')
    return {'field': field, 'references': rows[:300], 'tests': tests[:200], 'tasks': tasks, 'kinds': kinds, 'risk': risk,
            'summary': (f'{field} is used in {len(rows)} place{"s" if len(rows) != 1 else ""} across {len(tasks)} '
                        f'task{"s" if len(tasks) != 1 else ""} and {len(tests)} test case{"s" if len(tests) != 1 else ""}.'),
            'advice': advice}


# ---------------------------------------------------------------------------
# Cost and latency estimate

def _calls(project: dict, task: dict, seen: set) -> list[dict]:
    """Activities executed per run of a task, including called sub tasks (each task counted once)."""
    if task.get('id') in seen:
        return []
    seen.add(task.get('id'))
    names = {str(t.get('id')): t for t in _tasks(project)}
    names.update({str(t.get('name')): t for t in _tasks(project)})
    result = []
    for activity in _activities(task):
        if activity.get('type') == 'call_task':
            cfg = activity.get('config') or {}
            callee = names.get(str(cfg.get('taskId') or cfg.get('task') or cfg.get('taskName') or cfg.get('subtask') or ''))
            if callee:
                result.extend(_calls(project, callee, seen))
            continue
        if activity.get('type') in ('start', 'end', 'catch', 'throw', 'rethrow'):
            continue
        result.append(activity)
    return result


def estimate(project: dict, messages_per_day: int = 10000) -> dict:
    """Order-of-magnitude runs, connector calls and latency per starter task. Not a measurement."""
    clean = _clean_project(project)
    callers = _callers(clean)
    flows = []
    for task in _tasks(clean):
        trigger = _trigger(task, callers)
        if trigger.startswith(('Called by',)):
            continue
        executed = _calls(clean, task, set())
        if not executed:
            continue
        timer = next((a for a in _activities(task) if a.get('type') == 'timer'), None)
        starter = next((a for a in _activities(task) if _pair(a) in STARTERS and a.get('type') != 'timer'), None)
        runs, basis = None, ''
        if timer is not None:
            cfg = timer.get('config') or {}
            if str(cfg.get('scheduleMode') or '').lower() == 'cron':
                runs = runs_per_day(str(cfg.get('cronExpression') or ''))
                basis = 'schedule'
            elif cfg.get('repeatEnabled') and str(cfg.get('interval') or '').isdigit():
                seconds = int(cfg['interval']) * {'seconds': 1, 'minutes': 60, 'hours': 3600, 'days': 86400}.get(
                    str(cfg.get('unit') or 'seconds'), 1)
                runs, basis = (86400 // max(1, seconds)), 'interval'
        elif starter is not None:
            runs, basis = max(0, int(messages_per_day)), 'assumed message volume'
        connectors = [a for a in executed if a.get('type') not in FLOW_ONLY or a.get('type') == 'http_response']
        connectors = [a for a in connectors if a is not starter and a.get('type') != 'http_response']
        typical = sum(TYPICAL_MS.get(str(a.get('type')), 20) for a in executed if a is not starter and a is not timer)
        worst = 0
        for activity in connectors:
            cfg = activity.get('config') or {}
            advanced = cfg.get('advanced') if isinstance(cfg.get('advanced'), dict) else {}
            timeout = cfg.get('timeoutSeconds') or cfg.get('timeout') or advanced.get('timeoutSeconds')
            timeout_ms = int(float(timeout) * 1000) if isinstance(timeout, (int, float, str)) and str(timeout).replace('.', '', 1).isdigit() \
                else DEFAULT_TIMEOUT_MS
            attempts = 1 + (int(advanced.get('retryCount') or 0) if advanced.get('retryEnabled') and str(advanced.get('retryCount', 0)).isdigit() else 0)
            waits = 0
            if attempts > 1:
                interval = float(advanced.get('retryIntervalSeconds') or 5) if str(advanced.get('retryIntervalSeconds', 5)).replace('.', '', 1).isdigit() else 5.0
                exponential = str(advanced.get('retryBackoff') or '').lower() == 'exponential'
                waits = sum(interval * (2 ** n if exponential else 1) for n in range(attempts - 1)) * 1000
            worst += timeout_ms * attempts + int(waits)
        flows.append({'task': task.get('name'), 'trigger': trigger, 'runsPerDay': runs, 'basis': basis,
                      'activitiesPerRun': len(executed), 'connectorCallsPerRun': len(connectors),
                      'connectorCallsPerDay': None if runs is None else runs * len(connectors),
                      'typicalLatencyMs': typical, 'worstCaseLatencyMs': worst + typical,
                      'connectors': list(dict.fromkeys(_label(a) for a in connectors))})
    notes = ['Latencies are typical values per connector type, not measurements; check them against a Run.',
             'Worst case assumes every connector call times out and uses all of its retries.']
    if any(f['basis'] == 'assumed message volume' for f in flows):
        notes.append(f'Event and listener flows assume {messages_per_day:,} messages a day; change the volume to re-estimate.')
    return {'flows': flows, 'messagesPerDay': messages_per_day, 'notes': notes}


# ---------------------------------------------------------------------------
# Fix suggestions for a failed run

FIX_RULES = [
    ('auth', r'\b(?:401|403|unauthori[sz]ed|forbidden|authentication\s+failed|access\s+denied|invalid\s+(?:credentials|token|api\s*key)|'
             r'login\s+failed|permission\s+denied\s+\(publickey)', 'The target rejected the credentials.',
     ['Check the connection user, password or token property for this environment (never in the project file).',
      'Confirm the account has permission for the operation (read, write, publish).',
      'For OAuth, check the token URL, client id and scopes.']),
    ('not_found', r'\b(?:404|not\s+found|no\s+such\s+(?:file|table|topic|queue|bucket|key)|does\s+not\s+exist|unknown\s+topic|'
                  r'FILE_NOT_FOUND|NoSuchKey|NoSuchBucket|ORA-00942|relation\s+"?[\w.]+"?\s+does\s+not\s+exist)',
     'A path, table, topic, queue, bucket or URL does not exist in this environment.',
     ['Compare the name in the activity settings with the target system (case matters for many brokers and stores).',
      'Check environment properties that build the name, such as a base URL or schema prefix.',
      'Create the missing topic, queue, folder or table, or point the activity at the right one.']),
    ('rate_limit', r'\b(?:429|too\s+many\s+requests|rate\s*limit\w*|throttl\w*|quota\s+exceeded)',
     'The target is rate limiting the flow.',
     ['Enable retries with exponential backoff on 429 for the calling activity.',
      'Add a Rate Limit activity before the call, or lower the schedule frequency.']),
    ('timeout', r'\b(?:time[d]?\s*out|timeout|deadline\s+exceeded|read\s+timed\s+out|504|gateway\s+timeout|TIMEOUT)\b',
     'A call took longer than its timeout.',
     ['Raise the activity timeout if the target is known to be slow.',
      'Enable retries on timeouts with backoff so transient slowness recovers.',
      'Check network latency and the target system load.']),
    ('connection', r'\b(?:connection\s+(?:refused|reset|closed|error)|could\s+not\s+connect|unreachable|no\s+route\s+to\s+host|'
                   r'name\s+or\s+service\s+not\s+known|getaddrinfo|nodename\s+nor\s+servname|broker\s+(?:not\s+available|unavailable)|'
                   r'NoBrokersAvailable|ECONNREFUSED|502|503|service\s+unavailable|bad\s+gateway)',
     'MINA could not reach the target system.',
     ['Check the host, port and base URL properties of the connection for this environment.',
      'Confirm the target is running and that firewalls and proxies allow the connection.',
      'Enable retries on connection errors and 502/503 so short outages recover.']),
    ('tls', r'\b(?:certificate\s+verify\s+failed|ssl|tls|handshake|self[- ]signed|CERTIFICATE_VERIFY_FAILED)\b',
     'The secure connection could not be established.',
     ['Install the target certificate chain in the trust store used by the runtime.',
      'Check that the host name matches the certificate and that the TLS version is supported.']),
    ('property', r'\$\{properties\.[\w.-]+\}|\bproperty\s+[\w.-]+\s+(?:is\s+)?(?:missing|not\s+set|undefined)|unresolved\s+reference',
     'A setting refers to an environment property that has no value.',
     ['Open Environment properties and fill the property for the environment you are running.',
      'Password properties are entered per environment and are never stored in exports.']),
    ('parse', r'\b(?:json\s*decode|expecting\s+value|invalid\s+json|unexpected\s+token|xml\s+syntax|not\s+well[- ]formed|'
              r'parse\s+error|could\s+not\s+parse|PARSE\w*|unexpected\s+end\s+of)',
     'The message is not in the format the parser expects.',
     ['Look at the received payload in Debug: it may be XML, CSV or empty instead of JSON.',
      'Route unparseable messages to a dead-letter destination instead of failing the flow.']),
    ('validation', r'\b(?:schema\s+validation|validation\s+(?:failed|error)|is\s+a\s+required\s+property|VALIDATION\w*|'
                   r'does\s+not\s+match|not\s+of\s+type)',
     'The message does not satisfy the contract or a validation rule.',
     ['Compare the payload with the task input schema; a renamed or missing field is the usual cause.',
      'Use the change impact analysis on the field to find every place that reads it.']),
    ('mapping', r'\b(?:mapping|mapper|expression)\b.*\b(?:null|none|missing|not\s+found|failed)\b|\bKeyError\b|cannot\s+read\s+propert',
     'A mapping read a field that is missing from the input.',
     ['Give the mapping a default value or guard it with a condition.',
      'Check that the source path matches the actual payload structure (arrays need [] paths).']),
    ('sql', r'\b(?:syntax\s+error|ORA-\d{5}|SQLSTATE|duplicate\s+key|unique\s+constraint|foreign\s+key|column\s+"?[\w.]+"?\s+does\s+not\s+exist|'
            r'invalid\s+column|integrity\s+error|deadlock)',
     'The database rejected the SQL statement.',
     ['Check the column names and parameter bindings of the statement.',
      'For duplicate keys, switch the insert to an upsert or deduplicate the messages first.',
      'Retry deadlocks; they are transient.']),
    ('scheduler', r'\b(?:SCHEDULER|scheduler\s+requires|invalid\s+cron|cron\s+expression)',
     'The Scheduler is not configured.',
     ['Set a cron expression, or a first run date/time with a repeat interval.']),
    ('disk', r'\b(?:no\s+space\s+left|disk\s+full|quota|permission\s+denied|access\s+is\s+denied|read-only\s+file\s+system)',
     'The file system refused the operation.',
     ['Check the folder permissions of the runtime account and free disk space.',
      'Point the file activity at a folder the runtime can write to.']),
    ('payload_size', r'\b(?:413|payload\s+too\s+large|message\s+too\s+large|RecordTooLargeException|max(?:imum)?\s+message\s+size)',
     'The message is larger than the target accepts.',
     ['Split the message into smaller records, or compress it, before delivery.',
      'Use the claim-check pattern for large documents.']),
]
TRANSIENT = {'rate_limit', 'timeout', 'connection'}


def _activity_named(project, name):
    if not name:
        return None, None
    lowered = str(name).lower()
    for task in _tasks(project):
        for activity in _activities(task):
            if lowered in (str(activity.get('id')).lower(), str(activity.get('name')).lower()):
                return task, activity
    return None, None


def fix_suggestions(fault: str = '', logs: list | None = None, project: dict | None = None) -> dict:
    """Likely causes and fixes for a failed run. Deterministic; the inputs are redacted before analysis."""
    entries = [e for e in logs or [] if isinstance(e, dict)][:500]
    errors = [e for e in entries if str(e.get('level', '')).upper() in ('ERROR', 'FATAL', 'CRITICAL') or e.get('faultType')]
    text_parts = [redact(str(fault or ''))[:20000]]
    for entry in errors[:50]:
        text_parts.append(redact(' '.join(str(entry.get(k) or '') for k in ('faultType', 'message', 'cause', 'code')))[:2000])
    text = '\n'.join(part for part in text_parts if part.strip())
    if not text.strip():
        return {'suggestions': [], 'summary': 'Paste the fault message or choose a run with errors to get suggestions.',
                'activity': None, 'provider': 'local'}
    clean = _clean_project(project) if isinstance(project, dict) and isinstance(project.get('tasks'), list) else None
    activity_name = next((str(e.get('activityName') or e.get('activity') or '') for e in errors if e.get('activity') or e.get('activityName')), '')
    if not activity_name:
        match = re.search(r'\b(?:activity|at)\s+["“]?([\w .-]{2,60}?)["”]?\s*(?:failed|faulted|:)', text, re.I)
        activity_name = match[1].strip() if match else ''
    task, activity = _activity_named(clean, activity_name) if clean else (None, None)
    suggestions = []
    for key, pattern, cause, steps in FIX_RULES:
        if re.search(pattern, text, re.I):
            suggestion = {'id': key, 'cause': cause, 'steps': list(steps), 'transient': key in TRANSIENT}
            if activity is not None:
                suggestion['activity'] = f'{task.get("name")} / {_name(activity)}'
                if key in TRANSIENT and not _retry(activity):
                    suggestion['steps'].insert(0, f'“{_name(activity)}” has no retry policy: turn on Retry in its Advanced settings '
                                                  '(3 attempts, exponential backoff, transient faults only).')
                if key == 'property':
                    names = sorted(set(re.findall(r'\$\{properties\.([\w.-]+)\}', json.dumps(activity.get('config') or {}))))
                    if names:
                        suggestion['steps'].insert(0, 'This activity reads ' + ', '.join(names) + '.')
            suggestions.append(suggestion)
    if not suggestions:
        suggestions.append({'id': 'unknown', 'cause': 'The fault does not match a known pattern.', 'transient': False,
                            'steps': ['Open the run in Debug and step to the failing activity to see its input and settings.',
                                      'Check the activity setup warnings in the editor.']})
    fault_types = sorted({str(e['faultType']) for e in errors if e.get('faultType')})[:10]
    summary = suggestions[0]['cause'] + (f' Fault types: {", ".join(fault_types)}.' if fault_types else '')
    return {'suggestions': suggestions[:6], 'summary': summary,
            'activity': f'{task.get("name")} / {_name(activity)}' if activity is not None else (activity_name or None),
            'faultTypes': fault_types, 'errorsAnalysed': len(errors), 'provider': 'local'}


# ---------------------------------------------------------------------------
# Design document

def design_document(project: dict, requirement: str = '', messages_per_day: int = 10000) -> dict:
    """A Markdown design document of the integration. Contains no credential or property value."""
    clean = _clean_project(project)
    explanation = explain_project(clean)
    cost = estimate(clean, messages_per_day)
    criteria = acceptance_criteria(requirement, clean) if requirement and requirement.strip() else None
    name = _text(clean.get('name') or 'Integration')
    packaging = clean.get('packaging') if isinstance(clean.get('packaging'), dict) else {}
    lines = [f'# {name} — design document', '',
             f'_Generated by MINA AI Build on {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}. '
             'Credential and property values are never included._', '']
    if clean.get('description'):
        lines += ['## Description', '', _text(clean['description']).strip()[:4000], '']
    if requirement and requirement.strip():
        lines += ['## Requirement', '', '> ' + redact(requirement.strip()).replace('\n', '\n> '), '']
    lines += ['## Overview', '', explanation['markdown'].strip(), '']
    if criteria and criteria['criteria']:
        lines += ['## Acceptance criteria and traceability', '', criteria['summary'], '',
                  '| ID | Criterion | Status | Activities | Tests |', '|---|---|---|---|---|']
        for row in criteria['criteria']:
            cells = [row['id'], row['criterion'], row['status'], '; '.join(row['activities']) or '—', '; '.join(row['tests'][:3]) or '—']
            lines.append('| ' + ' | '.join(cell.replace('|', '\\|') for cell in cells) + ' |')
        lines.append('')
    if cost['flows']:
        lines += ['## Volume and latency estimate', '',
                  '| Task | Runs/day | Connector calls/run | Calls/day | Typical latency | Worst case |', '|---|---|---|---|---|---|']
        for flow in cost['flows']:
            lines.append(f'| {flow["task"]} | {flow["runsPerDay"] if flow["runsPerDay"] is not None else "on demand"} | '
                         f'{flow["connectorCallsPerRun"]} | {flow["connectorCallsPerDay"] if flow["connectorCallsPerDay"] is not None else "—"} | '
                         f'{flow["typicalLatencyMs"]} ms | {round(flow["worstCaseLatencyMs"] / 1000, 1)} s |')
        lines += ['', *[f'- {note}' for note in cost['notes']], '']
    if explanation['properties']:
        lines += ['## Environment properties', '', 'Set these per environment before deploying (values are not shown):', '',
                  *[f'- `{prop}`' for prop in explanation['properties']], '']
    environments = sorted((clean.get('properties') or {}).keys()) if isinstance(clean.get('properties'), dict) else []
    if environments:
        lines += ['Environments: ' + ', '.join(environments) + '.', '']
    lines += ['## Deployment', '', f'- Artifact: {_text(packaging.get("artifact_name") or name)} {_text(packaging.get("version") or "")}'.rstrip(),
              f'- Format: {_text(packaging.get("format") or "mpkg")}, target {_text(packaging.get("target") or "on-prem")}.', '']
    markdown = '\n'.join(lines).rstrip() + '\n'
    filename = re.sub(r'[^A-Za-z0-9._-]+', '-', name).strip('-')[:80] or 'integration'
    return {'markdown': markdown, 'filename': f'{filename}-design.md'}
