"""Studio helpers that build MYPYUnit cases: record a live run, generate inputs, find volatile fields.

Everything here is Studio design-time only. Recorded mocks live in the project's
``test_suites``, which Run, Debug, packaging and the exported engine never read.
"""
from copy import deepcopy
import json
import re

from fastapi import APIRouter, HTTPException

from .mypyunit import CHANGES_EVERY_RUN, Probes, run_case

router = APIRouter()

MAX_RECORDED_BYTES = 512 * 1024
MAX_OUTCOMES = 1000
_UUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
_DATETIME = re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?')
_VOLATILE_KEYS = re.compile(
    r'(?i)^(timestamp|ts|time|now|datetime|created(at|on|date|time)?|updated(at|on|date|time)?|modified(at|on)?|'
    r'lastmodified|processed(at|on)?|received(at|on)?|sent(at|on)?|generated(at|on)?|'
    r'uuid|guid|nonce|etag|correlationid|runid|executionid|requestid|traceid|spanid|messageid|jobid|'
    r'x-request-id|x-correlation-id|date)$')


def _segment(key):
    return str(key).replace('~', '~0').replace('/', '~1')


def volatile_paths(value, limit=50):
    """Suggest JSON Pointers whose values change on every run (timestamps, UUIDs, run IDs).

    Array indexes are generalised to ``*`` so one rule covers every row.
    """
    found = []

    def visit(node, path, depth):
        if depth > 32 or len(found) >= limit:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                child_path = f'{path}/{_segment(key)}'
                if _VOLATILE_KEYS.match(str(key)) and not isinstance(child, (dict, list)):
                    if child_path not in found:
                        found.append(child_path)
                    continue
                visit(child, child_path, depth + 1)
        elif isinstance(node, list):
            for child in node[:200]:
                visit(child, f'{path}/*', depth + 1)
        elif isinstance(node, str) and path and (_UUID.fullmatch(node) or _DATETIME.fullmatch(node)):
            if path not in found:
                found.append(path)

    visit(value, '', 0)
    return found[:limit]


def _json_value(value, warnings, label):
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError):
        warnings.append(f'{label}: some values were not JSON and were recorded as text')
    try:
        return json.loads(json.dumps(value, default=str, allow_nan=False))
    except (TypeError, ValueError):
        return str(value)


class RecordingProbes(Probes):
    """Run activities live once and remember the outcome of every connector call."""

    def __init__(self):
        super().__init__({}, mock_only=False)
        self.recorded = {}
        self.warnings = []

    async def invoke(self, key, kind, config, invoke, fault_class, payload=None):
        if self.in_memory(kind, config) and config.get('operation') not in CHANGES_EVERY_RUN:
            return await super().invoke(key, kind, config, invoke, fault_class, payload)
        outcomes = self.recorded.setdefault(key, [])
        try:
            result = await super().invoke(key, kind, config, invoke, fault_class, payload)
        except Exception as error:
            if len(outcomes) < MAX_OUTCOMES:
                details = getattr(error, 'details', None)
                fault = {'message': str(error) or type(error).__name__,
                         'type': str(getattr(error, 'fault_type', '') or type(error).__name__)}
                if getattr(error, 'code', ''):
                    fault['code'] = str(error.code)
                if isinstance(details, dict) and details:
                    fault['details'] = _json_value(details, self.warnings, f'{key[0]}/{key[1]} fault details')
                outcomes.append({'fault': fault})
            raise
        if len(outcomes) < MAX_OUTCOMES:
            outcomes.append({'output': _json_value(result, self.warnings, f'{key[0]}/{key[1]} output')})
        return result

    def recorded_mocks(self):
        rows = []
        for (task, activity), outcomes in sorted(self.recorded.items()):
            if not outcomes:
                continue
            if len(outcomes) == 1:
                rows.append({'task': task, 'activity': activity, **outcomes[0]})
            else:
                rows.append({'task': task, 'activity': activity, 'sequence': outcomes})
        return rows


def _entry_start(task):
    from .models import effective_event_activities

    entries = effective_event_activities(task.activities, task.transitions)
    if len(entries) != 1 or entries[0].type != 'start':
        raise ValueError('Record and Generate need a task that begins with one Start activity.')
    return entries[0]


def _task(project, task_id):
    task = next((item for item in project.tasks if item.id == task_id), None)
    if task is None or task.library_origin:
        raise ValueError('Choose an editable task in this project.')
    return task


async def record_case(project, task_id, payload, environment, properties, *, timeout=30, name='', task_properties=None):
    """Run a task live once and turn the run into an offline regression case."""
    task = _task(project, task_id)
    _entry_start(task)
    if not isinstance(payload, dict):
        raise ValueError('Recorded input must be a JSON object.')
    if task_properties is not None and not isinstance(task_properties, dict):
        raise ValueError('Properties from the caller must be a JSON object of names and values.')
    sent = {'taskProperties': deepcopy(task_properties)} if task_properties else {}
    probes = RecordingProbes()
    observation = await run_case(project, {'task': task.id, 'input': deepcopy(payload), **sent}, environment, properties,
                                 'Run', timeout, probes=probes)
    status = observation['status']
    warnings = list(dict.fromkeys(probes.warnings))
    case = {'name': (name or f'Recorded - {task.name}')[:120], 'task': task.id, 'input': deepcopy(payload), **sent}
    if status == 'completed':
        case['expected'] = _json_value(observation['output'], warnings, 'Task result')
        ignore = volatile_paths(case['expected'])
        if ignore:
            case['ignorePaths'] = ignore
    else:
        case['expectedStatus'] = 'failed'
    mocks = probes.recorded_mocks()
    case['mocks'] = mocks
    counts = {(row['task'], row['activity']): row['times'] for row in observation['coverage']}
    verify = [{'task': t, 'activity': a, 'times': n} for (t, a), n in sorted(counts.items())]
    # Activities of the task under test that did not run must stay unused (routing regression check).
    verify += [{'task': task.id, 'activity': activity.id, 'times': 0} for activity in task.activities
               if (task.id, activity.id) not in counts]
    case['verify'] = verify[:1000]
    if any(group.type == 'transaction_jdbc' for group in getattr(task, 'groups', None) or []):
        warnings.append('This task uses a JDBC transaction loop, which MYPYUnit can only run in live mode.')
    size = len(json.dumps(case).encode())
    if size > MAX_RECORDED_BYTES:
        raise ValueError(f'The recorded case is {size // 1024} KiB. Use a smaller input (limit 512 KiB).')
    return {'status': status, 'case': case, 'warnings': warnings,
            'mocked': [{'task': row['task'], 'activity': row['activity'],
                        'calls': len(row.get('sequence', [row]))} for row in mocks]}


def _null_variants(project, task, start, baseline, validate):
    if not isinstance(baseline, dict):
        return []
    rows = []
    for key in list(baseline)[:24]:
        value = {**deepcopy(baseline), key: None}
        try:
            accepted = not validate(value)
        except (ValueError, TypeError):
            continue
        rows.append((f'Null value for {key}', value, accepted))
    return rows


def _length_variants(project, task, start, baseline, validate):
    """Strings one character longer than maxLength (JSON Schema Start contracts only)."""
    from .subtask_testing import configured_start_schema

    try:
        contract = configured_start_schema(project, task, start)[0]
        schema = json.loads(contract) if isinstance(contract, str) and not contract.lstrip().startswith('<') else contract
    except (ValueError, TypeError):
        return []
    properties = schema.get('properties') if isinstance(schema, dict) else None
    rows = []
    for key, definition in list((properties or {}).items())[:24]:
        limit = definition.get('maxLength') if isinstance(definition, dict) else None
        if key not in baseline or type(limit) is not int or not 0 <= limit < 4096:
            continue
        value = {**deepcopy(baseline), key: 'x' * (limit + 1)}
        try:
            accepted = not validate(value)
        except (ValueError, TypeError):
            continue
        rows.append((f'Longer than maxLength for {key}', value, accepted))
    return rows


def generate_cases(project, task_id):
    """Turn the Start schema into accept (happy-path, boundary, null) and reject (edge) cases."""
    from .debug_fixtures import task_input_suite
    from .subtask_testing import subtask_input, subtask_start

    task = _task(project, task_id)
    start = _entry_start(task)
    report = task_input_suite(project, task)
    if not report['cases'] or all(item['actual'] == 'unchecked' for item in report['cases']):
        raise ValueError('This task has no input contract. Select a JSON Schema or XSD under Start → Task input interface, '
                         'then generate cases.')
    try:
        subtask_start(task)
        checked = True
    except ValueError:
        checked = False
    cases, seen = [], set()

    def add(name, value, accepted):
        fingerprint = json.dumps(value, sort_keys=True, default=str)
        if not isinstance(value, dict) or fingerprint in seen or (not accepted and not checked):
            return
        seen.add(fingerprint)
        if accepted:
            row = {'name': f'Generated - {name}'[:120], 'task': task.id, 'input': value,
                   'assertions': [{'on': 'result', 'path': '', 'exists': True}]}
            if checked:
                row['validateInput'] = True
        else:
            row = {'name': f'Rejects - {name}'[:120], 'task': task.id, 'input': value,
                   'expectedStatus': 'input_rejected', 'verify': []}
        cases.append(row)

    baseline = None
    for item in report['cases']:
        add(item['name'], item['input'], item['expected'] == 'accept')
        if item['expected'] == 'accept' and isinstance(item['input'], dict) and (
                baseline is None or len(item['input']) > len(baseline)):
            baseline = item['input']
    if checked and baseline is not None:
        validate = lambda value: subtask_input(project, task, start, value)['errors']  # noqa: E731
        variants = _null_variants(project, task, start, baseline, validate)[:8]
        variants += _length_variants(project, task, start, baseline, validate)[:8]
        for name, value, accepted in variants:
            add(name, value, accepted)
    note = '' if checked else 'Rejection cases need a Subtask Start; only valid inputs were generated.'
    return {'taskId': task.id, 'contract': report['contract'], 'note': note, 'cases': cases[:40]}


def _studio():
    from . import main
    return main


async def _load(project_id, environment=None):
    import asyncio

    studio = _studio()
    project = await asyncio.to_thread(studio.get_project, project_id)
    if not project:
        raise HTTPException(404, 'Project not found')
    if environment is None:
        return project, None
    if isinstance(environment, str):
        studio.require_studio_environment(environment)
    if not isinstance(environment, str) or environment not in project.properties:
        raise HTTPException(400, 'Select an environment in this project')
    return project, studio._environment_values(project, environment)


@router.post('/api/projects/{project_id}/mypyunit/record')
async def record_mypyunit_case(project_id: str, payload: dict):
    if payload.get('confirmLive') is not True:
        raise HTTPException(400, 'Recording runs the task once with live connections. Confirm to continue.')
    environment = payload.get('environment')
    project, _ = await _load(project_id)
    environment = project.active_environment if environment is None else environment
    project, properties = await _load(project_id, environment)
    timeout = payload.get('timeoutSeconds', 30)
    if type(timeout) is not int or not 1 <= timeout <= 60:
        raise HTTPException(400, 'timeoutSeconds must be an integer from 1 to 60')
    name = payload.get('name', '')
    if not isinstance(name, str) or len(name) > 120:
        raise HTTPException(400, 'name must be text up to 120 characters')
    if not isinstance(payload.get('taskId'), str):
        raise HTTPException(400, 'Choose a task to record')
    try:
        if len(json.dumps(payload.get('input', {}), allow_nan=False).encode()) > MAX_RECORDED_BYTES:
            raise ValueError('Recorded input exceeds 512 KiB')
        return await record_case(project, payload['taskId'], payload.get('input', {}), environment, properties,
                                 timeout=timeout, name=name, task_properties=payload.get('taskProperties'))
    except TimeoutError as exc:
        raise HTTPException(408, 'The recorded run timed out') from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post('/api/projects/{project_id}/mypyunit/generate')
async def generate_mypyunit_cases(project_id: str, payload: dict):
    import asyncio

    project, _ = await _load(project_id)
    if not isinstance(payload.get('taskId'), str):
        raise HTTPException(400, 'Choose a task')
    try:
        return await asyncio.to_thread(generate_cases, project, payload['taskId'])
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc
