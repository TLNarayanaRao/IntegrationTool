"""Execution parity matrix: Run, Debug and the exported Python engine.

Every project in the corpus runs through

* Run -- ``WorkflowRuntime.run`` (the Studio Run endpoint and starters);
* Debug -- ``DebugManager`` driven four ways: Continue, Step Into every step
  (entering each Call Task), Step Over every step, and a breakpoint on every
  activity with Pause on error on, resumed with Continue;
* the exported engine -- ``engine_python_files`` written to disk and run with
  ``python -E`` in a clean interpreter (no backend on ``sys.path``).

Each path runs in its own folder (working directory and home directory), so
its side effects (files and SQLite rows) can be compared exactly. A path's
result is reduced to an observation: status, output, every activity output of
the entry task, which tasks ran and what they returned, the activity failures
that were logged, and the fault that escaped. Volatile values (identifiers,
timestamps, the per-path folder) are normalized; nothing else is.

Intended differences, documented here and nowhere else ignored:

* Debug pauses (that is the point); only finished sessions are compared.
* Debug's execution context carries ``debugSessionId`` and its JMS sender
  scope is the session; Run carries ``jmsSenderScope``. Both are dropped.
* Studio Debug opens a listener for a continuous starter (timer, consumer);
  MYPYUnit and the activity tester run it once with ``test_mode``. The matrix
  uses ``test_mode`` so the starter runs once, as Run and the engine do; the
  listener path is covered by ``ListenerParity`` below.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from app.debugger import DebugManager
from app.models import (Activity, CustomFunction, EnvironmentProperty, GroupDefinition, Project, SharedResource,
                        SharedVariable, TaskDefinition, TaskVariable, Transition, effective_event_activities)
from app.runtime import WorkflowRuntime

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / 'frontend' / 'public' / 'samples'

# ---------------------------------------------------------------- helpers


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier, config=config)


def chain(*ids):
    return [Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])]


def edge(source, target, kind='success', condition=''):
    return Transition(id=f'{source}-{target}-{kind}', source=source, target=target, type=kind, condition=condition)


def assign(identifier, variable, value):
    return act(identifier, 'basic', operation='assign', variable=variable, inputMappings={'value': value})


def task(identifier, activities, transitions, kind='starter', **fields):
    return TaskDefinition(id=identifier, name=identifier, kind=kind, activities=activities, transitions=transitions, **fields)


UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', re.I)
HEX_ID = re.compile(r'\b[0-9a-f]{32}\b')
STAMP = re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?')
DURATION = re.compile(r' in \d+(?:\.\d+)? ms| \(call setup \d+(?:\.\d+)? ms\)')
# A token bucket's wait is measured from the clock, so the rate-limit fault
# message ("retry after 4999 ms") can differ by a millisecond between paths.
RETRY_WAIT = re.compile(r'(retry after )\d+( ms)')
# Keys whose values legitimately differ between the paths (see module docstring).
VOLATILE = {'jmsSenderScope', 'debugSessionId', 'durationMs', 'elapsedMs', 'publishTiming',
            # A Python traceback names the module path and line of the engine copy that ran it.
            'stackTrace'}

# Sample projects whose outputs legitimately change on every run, by design:
# AES-GCM draws a fresh nonce (so ciphertext and envelopes differ), JWT claims
# carry the clock (iat/exp, and the token that embeds them), a token bucket
# refills with elapsed time, and claim-check expiry times come from the clock.
# These keys are dropped for that sample only; every other value is compared.
SAMPLE_VOLATILE = {
    'secure-partner-api': {'iv', 'ct', 'tag', 'envelope', 'iat', 'exp', 'nbf', 'token', 'jwt', 'signature',
                           'authorization', 'Authorization', 'expiresAt'},
    'signed-document-exchange': {'iv', 'ct', 'tag', 'envelope', 'expiresAt'},
    'high-volume-patterns': {'remainingTokens', 'retryAfterMs', 'retryAfterMilliseconds', 'retryAfterSeconds',
                             'expiresAt', 'storedAt'},
    # The .xlsx zip embeds write times, so its compressed size can vary by a byte.
    'email-order-intake': {'date', 'Date', 'messageId', 'contentBase64', 'workbookBase64', 'sizeBytes'},
}
# Files whose bytes embed the clock (an .xlsx zip records write times) or whose
# rows hold clock-derived expiry times: compared by presence only.
SAMPLE_VOLATILE_FILES = {
    'email-order-intake': ('.xlsx',),
    'high-volume-patterns': ('claim', 'rate', '.sqlite', '.db'),
}
# Sample tasks that need a real mail, directory or GraphQL server. They point at
# reserved *.example.com placeholders, so the matrix must not run them (it would
# make real DNS lookups); test_new_activity_samples runs them against local fakes.
SAMPLE_SERVER_TASKS = {
    'directory-sync': {'Update-Contact-Title'},
    'email-order-intake': {'Receive-And-Confirm'},
    'secure-partner-api': {'Call-Partner-GraphQL'},
}
_extra_volatile: set = set()
_volatile_files: tuple = ()


def normalize(value, folder: Path):
    roots = sorted({str(folder), folder.as_posix(), str(folder).replace('\\', '\\\\'),
                    str(folder.resolve()), folder.resolve().as_posix()}, key=len, reverse=True)

    def walk(item):
        if isinstance(item, dict):
            return {str(key): walk(child) for key, child in item.items()
                    if key not in VOLATILE and key not in _extra_volatile}
        if isinstance(item, (list, tuple)):
            return [walk(child) for child in item]
        if isinstance(item, Decimal):
            return {'$decimal': str(item)}
        if isinstance(item, (bytes, bytearray)):
            return {'$bytes': hashlib.sha256(item).hexdigest()}
        if isinstance(item, str):
            for root in roots:
                item = item.replace(root, '<dir>')
            item = item.replace('<dir>\\', '<dir>/')
            item = RETRY_WAIT.sub(r'\1<ms>\2', item)
            return HEX_ID.sub('<hex>', UUID.sub('<id>', STAMP.sub('<time>', item)))
        if isinstance(item, float) and item.is_integer() is False:
            return round(item, 9)
        return item

    return walk(value)


def observe(status, output, task_outputs, logs, task_id, fault, folder):
    entry = task_outputs.get(task_id) or {}
    activities = {key: record.get('output') for key, record in (entry.get('activities') or {}).items()}
    # Which Sub Tasks ran. Their results are compared through the Call Task
    # activity outputs: the per-task record of a Sub Task called from two
    # parallel branches holds whichever call finished last, which is a race.
    called = sorted(key for key in task_outputs if key != task_id)
    failures = sorted({(str(item.get('runtimeActivityId') or item.get('activityId') or ''),
                        DURATION.sub('', str(item.get('message') or '')))
                       for item in logs if item.get('level') == 'ERROR' and item.get('kind') == 'activity'})
    return normalize({'status': status, 'output': output, 'activities': activities, 'called': called,
                      'failures': [list(item) for item in failures],
                      'fault': fault if status != 'completed' else None}, folder)


def properties_of(project):
    return {item.key: item.value for item in project.properties.get(project.active_environment, [])}


def event_started(task_definition) -> bool:
    events = effective_event_activities(task_definition.activities, task_definition.transitions)
    return bool(events) and events[0].type != 'start'


@contextmanager
def isolated(folder: Path):
    """Run in ``folder``: working directory, home directory and MINA data directory."""
    home = folder / 'home'
    home.mkdir(parents=True, exist_ok=True)
    saved_cwd = os.getcwd()
    keys = ('HOME', 'USERPROFILE', 'MINA_DATA_DIR')
    saved = {key: os.environ.get(key) for key in keys}
    os.chdir(folder)
    os.environ.update(HOME=str(home), USERPROFILE=str(home), MINA_DATA_DIR=str(folder / 'data'))
    try:
        yield
    finally:
        os.chdir(saved_cwd)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


EXPORTED: dict[str, set] = {}  # folder -> files of the exported application written there


def side_effects(folder: Path):
    """Every file written under the folder; SQLite databases as their rows."""
    found = {}
    exported = EXPORTED.get(str(folder), set())
    for path in sorted(folder.rglob('*')):
        if not path.is_file() or path.suffix in ('.pyc',):
            continue
        relative = path.relative_to(folder).as_posix()
        if relative in exported:
            continue
        if relative.startswith(('data/', 'home/.mina/')) or relative.endswith(('-journal', '-wal', '-shm', '.lock')):
            continue  # engine bookkeeping (message state, watermarks) is compared through outputs
        if _volatile_files and any(marker in relative for marker in _volatile_files):
            found[relative] = '<volatile>'
            continue
        body = path.read_bytes()
        if body.startswith(b'SQLite format 3'):
            connection = sqlite3.connect(path)
            try:
                tables = [row[0] for row in connection.execute("select name from sqlite_master where type='table' order by name")]
                found[relative] = normalize({name: [list(row) for row in connection.execute(f'select * from "{name}" order by rowid')]
                                             for name in tables}, folder)
            finally:
                connection.close()
        else:
            try:
                found[relative] = normalize(body.decode('utf-8'), folder)
            except UnicodeDecodeError:
                found[relative] = hashlib.sha256(body).hexdigest()
    # File names may carry generated identifiers too.
    return {normalize(name, folder): value for name, value in found.items()}


# ------------------------------------------------------------------ paths


async def run_path(runtime, project, task_id, payload, folder):
    definition = next(item for item in project.tasks if item.id == task_id)
    result = await runtime.run(definition, json.loads(json.dumps(payload)), {item.id: item for item in project.resources},
                               properties_of(project), project=project, environment=project.active_environment)
    fault = (result.task_outputs.get(task_id) or {}).get('error', {}).get('message')
    return observe(result.status, result.output, result.task_outputs, result.logs, task_id, fault, folder)


DEBUG_MODES = ('continue', 'step_in', 'step_over', 'breakpoints')


async def debug_path(manager, project, task_id, payload, folder, mode='continue', max_actions=200000):
    definition = next(item for item in project.tasks if item.id == task_id)
    breakpoints = sorted({activity.id for item in project.tasks for activity in item.activities}) \
        if mode == 'breakpoints' else []
    view = manager.start(project, task_id, json.loads(json.dumps(payload)), {item.id: item for item in project.resources},
                         properties_of(project), breakpoints, project.active_environment,
                         pause_on_error=mode == 'breakpoints', capture_trace=mode != 'continue',
                         test_mode=event_started(definition))
    session = view['sessionId']
    action = {'continue': 'continue', 'breakpoints': 'continue', 'step_in': 'step_in', 'step_over': 'step_over'}[mode]
    actions = 0
    while view['status'] not in ('completed', 'failed', 'stopped'):
        actions += 1
        if actions > max_actions:
            raise AssertionError(f'Debug {mode} did not finish {task_id}')
        view = await manager.action(session, action)
    fault = next((item['message'] for item in reversed(view['logs'])
                  if item.get('level') == 'ERROR' and not item.get('kind')), None)
    return observe(view['status'], view['output'], view['taskOutputs'], view['logs'], task_id, fault, folder), actions


EXPORT_SCRIPT = r'''
import asyncio, importlib, json, os, sys
from application.engine.json_exact import dumps_exact
cases, modules = json.loads(sys.stdin.read())
async def main():
    results = []
    for task_id, payload in cases:
        run = importlib.import_module(modules[task_id]).run
        result = await run(payload)
        fault = (result.task_outputs.get(task_id) or {}).get('error', {}).get('message')
        results.append({'status': result.status, 'output': result.output, 'taskOutputs': result.task_outputs,
                        'logs': [entry for entry in result.logs if entry.get('level') == 'ERROR'], 'fault': fault})
    from application.main import RUNTIME
    await RUNTIME.drain_background()
    return results
print(dumps_exact(asyncio.run(main()), default=str))
'''


def export_files(project):
    from app.raw_python import engine_python_files
    profiles = {name: [item.model_dump(mode='json') for item in values] for name, values in project.properties.items()}
    profiles = {project.active_environment: profiles.get(project.active_environment, []),
                **{name: values for name, values in profiles.items() if name != project.active_environment}}
    return engine_python_files(project.model_dump(mode='json'), profiles or {'local': []})


def write_files(directory, files):
    for name, body in files.items():
        target = Path(directory, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)


def clean_environment(folder: Path, **extra):
    environment = {key: value for key, value in os.environ.items() if not key.startswith(('PYTHON', 'MINA_'))}
    home = folder / 'home'
    home.mkdir(parents=True, exist_ok=True)
    environment.update(HOME=str(home), USERPROFILE=str(home), MINA_DATA_DIR=str(folder / 'data'), **extra)
    return environment


def export_path(project, cases, folder: Path):
    from app.raw_python import _identifier
    from app.json_exact import loads_exact
    files = export_files(project)
    modules = {item.id: f'application.tasks.task_{index}_{_identifier(item.id)}' for index, item in enumerate(project.tasks)}
    write_files(folder, files)
    EXPORTED[str(folder)] = set(files)
    completed = subprocess.run([sys.executable, '-E', '-c', EXPORT_SCRIPT], cwd=folder,
                               input=json.dumps([cases, modules]), capture_output=True, text=True, encoding='utf-8',
                               timeout=600, env=clean_environment(folder))
    if completed.returncode:
        raise AssertionError(completed.stderr[-4000:])
    raw = loads_exact(completed.stdout.strip().splitlines()[-1])
    return [observe(item['status'], item['output'], item['taskOutputs'], item['logs'], task_id, item['fault'], folder)
            for (task_id, _payload), item in zip(cases, raw)]


# ------------------------------------------------------------------ corpus


def sample_corpus():
    """(name, build, cases) for every runnable sample project."""
    corpus = []
    for path in sorted(SAMPLES.glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or 'tasks' not in data or 'id' not in data:
            continue  # catalogs, test suites and API contracts
        project = Project.model_validate(data)
        server_tasks = SAMPLE_SERVER_TASKS.get(path.stem, set())
        cases = [(item.id, {}) for item in project.tasks if not item.library_origin and item.id not in server_tasks]
        if cases:
            corpus.append((f'sample:{path.stem}', lambda folder, data=data: Project.model_validate(data), cases))
    return corpus


def sqlite_resource(folder: Path, ddl='create table orders (id text, total text)'):
    database = folder / 'flows.sqlite'
    connection = sqlite3.connect(database)
    connection.execute(ddl)
    connection.commit()
    connection.close()
    return SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(database)})


def family_project(folder: Path) -> Project:
    """One small flow per activity family, group type and Call Task variant."""
    out = 'out'
    tasks = [
        # Mapping: exact decimals, Unicode, nested arrays, custom functions and lookups.
        task('mapping', [act('start', 'start'),
                         act('map', 'mapper', mappings=[
                             {'target': 'total', 'source': '${input.a}', 'targetType': 'number', 'functions': ['number']},
                             {'target': 'name', 'source': '${input.name}', 'targetType': 'string', 'functions': ['upperCase']},
                             {'target': 'greeting', 'source': 'custom:greet(${input.name})', 'targetType': 'string'},
                             {'target': 'tier', 'source': 'requireLookup(${input.code}, "tiers")', 'targetType': 'string'},
                             {'target': 'price', 'source': '${input.price}', 'targetType': 'number', 'functions': [{'name': 'round', 'args': [2]}]},
                             {'target': 'source', 'constant': 'matrix', 'targetType': 'string'}]),
                         act('end', 'end')], chain('start', 'map', 'end')),
        # Formats: XML parse, JSON render and parse back.
        task('formats', [act('start', 'start'),
                         act('xml', 'xml', operation='parse', xmlString='${input.xml}'),
                         act('render', 'json', operation='render', source='${input.order}'),
                         act('parse', 'json', operation='parse', jsonString='${activities.render.output.content}'),
                         act('end', 'end', inputMappings={'xml': '${activities.xml.output.value}', 'json': '${activities.parse.output}'})],
             chain('start', 'xml', 'render', 'parse', 'end')),
        # Files: write text, write binary from base64, read both back, list.
        task('files', [act('start', 'start'),
                       act('text', 'file', operation='write', createDirectories=True, overwrite=True,
                           inputMappings={'filePath': f'"{out}/ünïcødé.txt"', 'textContent': '${input.text}'}),
                       act('binary', 'file', operation='write', createDirectories=True, overwrite=True, contentType='binary',
                           inputMappings={'filePath': f'"{out}/blob.bin"', 'binaryContent': '${input.blob}'}),
                       act('readText', 'file', operation='read', inputMappings={'filePath': f'"{out}/ünïcødé.txt"'}),
                       act('end', 'end', inputMappings={'text': '${activities.readText.output.textContent}'})],
             chain('start', 'text', 'binary', 'readText', 'end')),
        # JDBC with a transaction that commits or rolls back, and a typed Catch.
        task('jdbc', [act('start', 'start'),
                      act('insert', 'jdbc', operation='insert', resourceId='db', sql='insert into orders(id, total) values (?, ?)',
                          inputMappings={'parameters': ['${input.id}', '${input.total}']}),
                      act('check', 'throw', message='too large', errorType='TOO_LARGE', code='T1'),
                      act('ok', 'basic', operation='empty'),
                      act('query', 'jdbc', operation='query', resourceId='db', sql='select id, total from orders order by id'),
                      act('end', 'end', inputMappings={'rows': '${activities.query.output.rows}'}),
                      act('catch', 'catch', catchAll=False, errorType='TOO_LARGE'),
                      act('caught', 'end', inputMappings={'type': '${context.error.type}', 'code': '${context.error.code}'})],
             [edge('start', 'insert'), edge('insert', 'check', 'success_condition', '${input.total} > 100'),
              edge('insert', 'ok', 'success_no_match'), edge('check', 'ok'), edge('ok', 'query'), edge('query', 'end'),
              edge('catch', 'caught')],
             groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx',
                                     member_activity_ids=['insert', 'check', 'ok'], config={'resourceId': 'db'})]),
        # Loops: for each with an exclusive condition, while, repeat on error, nested call.
        task('loops', [act('start', 'start'),
                       assign('sum', 'total', 'add(${vars.total}, ${vars.currentElement})'),
                       act('call', 'call_task', taskId='double', inputMappings={'n': '${vars.currentElement}'}),
                       assign('collect', 'doubled', 'concat(${vars.doubled}, ${activities.call.output.n}, ",")'),
                       act('end', 'end', inputMappings={'total': '${vars.total}', 'doubled': '${vars.doubled}'})],
             chain('start', 'sum', 'call', 'collect', 'end'),
             task_variables=[TaskVariable(name='total', data_type='integer', value=0),
                             TaskVariable(name='doubled', data_type='string', value='')],
             groups=[GroupDefinition(id='each', type='for_each', name='Each', member_activity_ids=['sum', 'call', 'collect'],
                                     config={'source': '${input.items}'})]),
        task('double', [act('start', 'start'), act('end', 'end', inputMappings={'n': 'multiply(${input.n}, 2)'})],
             chain('start', 'end'), kind='subtask'),
        # Call Task variants: dynamic id, output variable, spawn, error policy, non-object result.
        task('calls', [act('start', 'start'),
                       act('dynamic', 'call_task', dynamicTaskId='${input.target}', inputMappings={'n': '3'}),
                       act('kept', 'call_task', taskId='double', outputName='keptResult', inputMappings={'n': '5'}),
                       act('spawned', 'call_task', taskId='double', spawn=True, inputMappings={'n': '7'}),
                       act('tolerated', 'call_task', taskId='failing', errorPolicy={'action': 'continue'}),
                       act('end', 'end', inputMappings={'dynamic': '${activities.dynamic.output}', 'kept': '${vars.keptResult}',
                                                        'spawned': '${activities.spawned.output}',
                                                        'tolerated': '${activities.tolerated.output.type}'})],
             chain('start', 'dynamic', 'kept', 'spawned', 'tolerated', 'end')),
        task('failing', [act('start', 'start'), act('fail', 'throw', message='sub failed', errorType='SUB_FAULT',
                                                     code='S1', details={'why': 'always'}),
                         act('end', 'end')], chain('start', 'fail', 'end'), kind='subtask'),
        # Faults: rethrow through two levels, error transition, uncaught typed fault.
        task('faults', [act('start', 'start'), act('call', 'call_task', taskId='rethrower'),
                        act('end', 'end'),
                        act('catch', 'catch'),
                        act('caught', 'end', inputMappings={'type': '${context.error.type}', 'code': '${context.error.code}',
                                                            'details': '${context.error.details}',
                                                            'message': '${context.error.message}'})],
             chain('start', 'call', 'end') + chain('catch', 'caught')),
        task('rethrower', [act('start', 'start'), act('call', 'call_task', taskId='failing'), act('end', 'end'),
                           act('catch', 'catch'), act('note', 'log', inputMappings={'message': 'concat("saw ", ${context.error.type})'}),
                           act('rethrow', 'rethrow')],
             chain('start', 'call', 'end') + chain('catch', 'note', 'rethrow'), kind='subtask'),
        task('routed', [act('start', 'start'), act('boom', 'throw', message='routed', errorType='ROUTED'),
                        act('end', 'end'),
                        act('handled', 'end', inputMappings={'message': '${context.error.message}'})],
             [edge('start', 'boom'), edge('boom', 'end'), edge('boom', 'handled', 'error')]),
        task('uncaught', [act('start', 'start'), act('boom', 'throw', message='no handler', errorType='NOPE', code='N1'),
                          act('end', 'end')], chain('start', 'boom', 'end')),
        # Shared variables (application and job), properties and environment values.
        task('shared', [act('start', 'start'),
                        act('app', 'basic', operation='set_shared_variable', name='appCounter', scope='application',
                            inputMappings={'value': '${input.n}'}),
                        act('job', 'basic', operation='set_shared_variable', name='jobToken', scope='job',
                            inputMappings={'value': 'concat("t-", ${input.n})'}),
                        act('read', 'call_task', taskId='reader'),
                        act('end', 'end', inputMappings={'seen': '${activities.read.output}',
                                                         'region': '${properties.app.region}',
                                                         'limit': '${properties.app.limit}',
                                                         'env': '${context.environment}'})],
             chain('start', 'app', 'job', 'read', 'end')),
        task('reader', [act('start', 'start'),
                        act('app', 'basic', operation='get_shared_variable', name='appCounter', scope='application'),
                        act('job', 'basic', operation='get_shared_variable', name='jobToken', scope='job'),
                        act('end', 'end', inputMappings={'app': '${activities.app.output.value}',
                                                         'job': '${activities.job.output.value}'})],
             chain('start', 'app', 'job', 'end'), kind='subtask'),
        # Message state: deduplicate the same key twice.
        task('dedup', [act('start', 'start'),
                       act('first', 'basic', operation='deduplicate', messageKey='${input.key}'),
                       act('second', 'basic', operation='deduplicate', messageKey='${input.key}'),
                       act('end', 'end', inputMappings={'first': '${activities.first.output}',
                                                        'second': '${activities.second.output}'})],
             chain('start', 'first', 'second', 'end')),
        # Parallel fork/join with variable merge, and Pick First / Scatter-Gather groups.
        task('parallel', [act('start', 'start'), assign('a', 'x', '1'), assign('b', 'y', '2'),
                          act('join', 'basic', operation='empty'),
                          act('end', 'end', inputMappings={'x': '${vars.x}', 'y': '${vars.y}'})],
             [edge('start', 'a'), edge('start', 'b'), edge('a', 'join'), edge('b', 'join'), edge('join', 'end')],
             task_variables=[TaskVariable(name='x', data_type='integer', value=0),
                             TaskVariable(name='y', data_type='integer', value=0)]),
        # Retry group: fails twice, then succeeds.
        task('retry', [act('start', 'start'),
                       assign('remember', 'tries', 'add(${vars.tries}, 1)'),
                       act('fail', 'throw', message='flaky', errorType='FLAKY'),
                       act('ok', 'basic', operation='empty'),
                       act('end', 'end', inputMappings={'tries': '${vars.tries}'})],
             [edge('start', 'remember'), edge('remember', 'fail', 'success_condition', '${vars.tries} < 3'),
              edge('remember', 'ok', 'success_no_match'), edge('fail', 'ok'), edge('ok', 'end')],
             task_variables=[TaskVariable(name='tries', data_type='integer', value=0)],
             groups=[GroupDefinition(id='again', type='repeat_on_error', name='Again',
                                     member_activity_ids=['remember', 'fail', 'ok'], config={'maxRetries': 5, 'retryDelay': 0,
                                             'stopCondition': '${vars.tries} >= 5'})]),
        # Critical section around a counter in a parallel for each.
        task('critical', [act('start', 'start'), assign('work', 'seen', 'add(${vars.seen}, 1)'),
                          act('end', 'end', inputMappings={'seen': '${vars.seen}'})],
             chain('start', 'work', 'end'), task_variables=[TaskVariable(name='seen', data_type='integer', value=0)],
             groups=[GroupDefinition(id='lock', type='critical_section', name='Lock', member_activity_ids=['work'],
                                     config={'lockName': 'matrix-lock'})]),
    ]
    project = Project(
        id='parity-matrix', name='Parity Matrix', tasks=tasks, resources=[sqlite_resource(folder)],
        custom_functions=[CustomFunction(id='greet', name='greet', parameters=['who'], expression='concat("Hello ", $who)')],
        shared_variables=[SharedVariable(name='appCounter', scope='application', data_type='integer', value=0),
                          SharedVariable(name='jobToken', scope='job', data_type='string', value='')],
        lookup_tables={'tiers': {'*': {'G': 'Gold', 'S': 'Silver'}}},
        properties={'local': [EnvironmentProperty(key='app.region', value='emea'),
                              EnvironmentProperty(key='app.limit', value=5, data_type='integer')]},
        active_environment='local')
    return project


FAMILY_CASES = [
    ('mapping', {'a': '12345678901234567.89', 'name': 'zoë', 'code': 'G', 'price': '2.675'}),
    ('formats', {'xml': '<order id="7"><line sku="ä">2</line></order>', 'order': {'id': 7, 'price': 12.50, 'name': '東京'}}),
    ('files', {'text': 'Grüße — 東京 ✓', 'blob': 'AAEC/w=='}),
    ('jdbc', {'id': 'o1', 'total': '5.10'}), ('jdbc', {'id': 'o2', 'total': '500'}),
    ('loops', {'items': [1, 2, 3]}), ('loops', {'items': []}),
    ('calls', {'target': 'double'}), ('calls', {'target': 'missing-task'}),
    ('faults', {}), ('routed', {}), ('uncaught', {}),
    ('shared', {'n': 4}), ('shared', {'n': 9}),
    ('dedup', {'key': 'k-1'}),
    ('parallel', {}), ('retry', {}), ('critical', {}),
]


# ---------------------------------------------------------------- driver


def matrix(test, name, build, cases, *, debug_modes=DEBUG_MODES, export=True):
    """Run every case in every path; compare each Debug mode and the export with Run."""
    with tempfile.TemporaryDirectory() as root:
        root = Path(root)
        folders = {path: root / path for path in ('run', 'export', *(f'debug-{mode}' for mode in debug_modes))}
        for folder in folders.values():
            folder.mkdir(parents=True)
        observed = {}

        async def studio(path, folder):
            project = build(folder)
            results = []
            if path == 'run':
                runtime = WorkflowRuntime()
                for task_id, payload in cases:
                    results.append(await asyncio.wait_for(run_path(runtime, project, task_id, payload, folder), 120))
                await runtime.drain_background()
            else:
                mode = path.removeprefix('debug-')
                manager = DebugManager(WorkflowRuntime())
                for task_id, payload in cases:
                    result, _actions = await asyncio.wait_for(debug_path(manager, project, task_id, payload, folder, mode), 120)
                    results.append(result)
                await manager.runtime.drain_background()
            return results

        for path, folder in folders.items():
            with isolated(folder):
                if path == 'export':
                    if export:
                        observed[path] = export_path(build(folder), cases, folder)
                else:
                    observed[path] = asyncio.run(studio(path, folder))
        effects = {path: side_effects(folder) for path, folder in folders.items() if path in observed}
        for path in observed:
            if path == 'run':
                continue
            for (task_id, payload), expected, actual in zip(cases, observed['run'], observed[path]):
                with test.subTest(corpus=name, path=path, task=task_id, payload=payload):
                    test.assertEqual(actual, expected, f'{path} differs from Run for {name}/{task_id}')
            with test.subTest(corpus=name, path=path, check='side effects'):
                test.assertEqual(effects[path], effects['run'], f'{path} side effects differ from Run for {name}')
        return observed['run'], effects['run']


class SampleParity(unittest.TestCase):
    maxDiff = None

    def test_every_sample_project_agrees_in_every_path(self):
        corpus = sample_corpus()
        self.assertGreaterEqual(len(corpus), 25)
        global _extra_volatile, _volatile_files
        try:
            for name, build, cases in corpus:
                stem = name.removeprefix('sample:')
                _extra_volatile = SAMPLE_VOLATILE.get(stem, set())
                _volatile_files = SAMPLE_VOLATILE_FILES.get(stem, ())
                matrix(self, name, build, cases)
        finally:
            _extra_volatile, _volatile_files = set(), ()


class FamilyParity(unittest.TestCase):
    maxDiff = None

    def test_activity_families_groups_calls_and_faults_agree_in_every_path(self):
        ran, effects = matrix(self, 'families', family_project, FAMILY_CASES)
        results = {f'{task_id}:{json.dumps(payload, sort_keys=True)}': item for (task_id, payload), item in zip(FAMILY_CASES, ran)}
        # Pin the agreed answers so the paths cannot agree on a wrong one.
        mapping = results['mapping:' + json.dumps(FAMILY_CASES[0][1], sort_keys=True)]
        self.assertEqual(mapping['status'], 'completed', mapping)
        self.assertEqual(mapping['output']['greeting'], 'Hello zoë')
        self.assertEqual(mapping['output']['tier'], 'Gold')
        self.assertEqual(results['jdbc:{"id": "o2", "total": "500"}']['output'], {'type': 'TOO_LARGE', 'code': 'T1'})
        self.assertEqual(effects['flows.sqlite'], {'orders': [['o1', '5.10']]})
        self.assertEqual(results['loops:{"items": [1, 2, 3]}']['output'], {'total': 6, 'doubled': '2,4,6,'})
        faults = results['faults:{}']['output']
        self.assertEqual((faults['type'], faults['code'], faults['details']), ('SUB_FAULT', 'S1', {'why': 'always'}))
        self.assertEqual(results['uncaught:{}']['status'], 'failed')
        self.assertEqual(results['retry:{}']['output'], {'tries': 3})
        self.assertEqual(results['parallel:{}']['output'], {'x': 1, 'y': 2})
        dedup = results['dedup:{"key": "k-1"}']['output']
        self.assertEqual((dedup['first']['duplicate'], dedup['second']['duplicate']), (False, True))
        self.assertEqual(effects['out/ünïcødé.txt'], 'Grüße — 東京 ✓')


class FaultCauseText(unittest.TestCase):
    def test_a_connector_exception_cause_is_published_as_text(self):
        # Run used to publish the raw exception object (e.g. LDAPSocketOpenError)
        # as the Catch cause; Debug and the exported engine publish its text.
        from app.faults import RuntimeFault
        fault = RuntimeFault('The directory server could not be reached', fault_type='LDAP_ERROR',
                             code='CONNECTION', cause=OSError('invalid server address'))
        payload = WorkflowRuntime.fault_payload(fault, 'lookup')
        self.assertEqual(payload['cause'], 'invalid server address')
        json.dumps(payload)
        typed = RuntimeFault('bad', fault_type='AVRO_ERROR', cause='ValueError')
        self.assertEqual(WorkflowRuntime.fault_payload(typed, 'a')['cause'], 'ValueError')


class FaultTextParity(unittest.TestCase):
    """An error raised without a message still says what failed, in every path.

    Symptom found by the matrix: with no broker, the AMQP and RabbitMQ samples
    failed in Run, Debug and the engine with an empty fault message
    ("Activity failed: ... / Receive Order: ") because the client library
    raises ``AMQPConnectionError()`` and MINA wraps it in ``MinaFault(str(exc))``.
    """

    def test_error_text_uses_the_first_cause_with_a_message_or_the_class_name(self):
        from app.runtime import MinaFault
        self.assertEqual(WorkflowRuntime.error_text(ValueError('bad value')), 'bad value')
        self.assertEqual(WorkflowRuntime.error_text(ConnectionRefusedError()), 'ConnectionRefusedError')
        for inner, expected in ((ConnectionResetError(), 'ConnectionResetError'),
                                (OSError('port 5672 refused'), 'port 5672 refused')):
            try:
                try:
                    raise inner
                except OSError as exc:
                    raise MinaFault(str(exc), fault_type='AMQPPluginException') from exc
            except MinaFault as wrapped:
                self.assertEqual(WorkflowRuntime.error_text(wrapped), expected)
                fault = WorkflowRuntime.fault_payload(wrapped, 'receive')
                self.assertEqual((fault['type'], fault['message']), ('AMQPPluginException', expected))

    def test_run_and_debug_report_a_message_for_a_silent_error(self):
        class SilentRuntime(WorkflowRuntime):
            async def execute_with_policy(self, activity, ctx):
                if activity.id == 'receive':
                    try:
                        raise ConnectionRefusedError()
                    except ConnectionRefusedError as exc:
                        from app.runtime import MinaFault
                        raise MinaFault(str(exc), fault_type='AMQPPluginException') from exc
                return await super().execute_with_policy(activity, ctx)

        project = Project(id='silent', name='Silent', active_environment='local', tasks=[
            task('t', [act('start', 'start'), act('receive', 'log', message='x'), act('end', 'end'),
                       act('catch', 'catch'),
                       act('caught', 'end', inputMappings={'message': '${context.error.message}',
                                                           'type': '${context.error.type}'})],
                 chain('start', 'receive', 'end') + chain('catch', 'caught'))])

        async def both():
            with tempfile.TemporaryDirectory() as root:
                folder = Path(root)
                ran = await run_path(SilentRuntime(), project, 't', {}, folder)
                debugged, _ = await debug_path(DebugManager(SilentRuntime()), project, 't', {}, folder, 'breakpoints')
                return ran, debugged

        ran, debugged = asyncio.run(both())
        self.assertEqual(ran['output'], {'message': 'ConnectionRefusedError', 'type': 'AMQPPluginException'})
        self.assertEqual(debugged, ran)
        self.assertEqual(ran['failures'], [['receive', 'Activity failed: t / receive: ConnectionRefusedError']])


TIMER = dict(operation='schedule', scheduleMode='dateTime', scheduledDateTime='2022-01-01T00:00:00Z',
             runOnceOnLocalStart=True, repeatEnabled=False)


def timer_project(sleep_ms=0):
    """A one-shot timer starter that writes what it computed, then (optionally) a marker after a pause."""
    steps = [act('start', 'timer', **TIMER),
             assign('count', 'n', 'add(${vars.n}, 41)'),
             act('begin', 'file', operation='write', createDirectories=True, overwrite=True,
                 inputMappings={'filePath': '"out/started.txt"',
                                'textContent': 'concat("tick ", ${vars.n}, " ", ${properties.app.region}, " ", ${context.environment})'}),
             act('wait', 'basic', operation='sleep', duration=sleep_ms, unit='milliseconds'),
             act('finish', 'file', operation='write', createDirectories=True, overwrite=True,
                 inputMappings={'filePath': '"out/done.txt"', 'textContent': '"done"'}),
             act('end', 'end', inputMappings={'n': '${vars.n}'})]
    flow = task('tick', steps, chain('start', 'count', 'begin', 'wait', 'finish', 'end'),
                task_variables=[TaskVariable(name='n', data_type='integer', value=1)])
    return Project(id='listener-parity', name='Listener Parity', tasks=[flow], active_environment='local',
                   properties={'local': [EnvironmentProperty(key='app.region', value='emea')]})


def start_engine(folder: Path, **environment):
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
    return subprocess.Popen([sys.executable, '-E', 'run.py'], cwd=folder, creationflags=flags,
                            env=clean_environment(folder, **environment), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding='utf-8')


def stop_signal():
    import signal
    return signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGTERM


class ListenerParity(unittest.TestCase):
    """A starter delivered as a starter: Run, a Debug listener session and the engine's main loop."""
    maxDiff = None

    def test_timer_starter_job_agrees_in_run_debug_listener_and_engine_main_loop(self):
        effects = {}
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for path in ('run', 'debug', 'engine'):
                folder = root / path
                folder.mkdir()
                with isolated(folder):
                    project = timer_project()
                    flow = project.tasks[0]
                    if path == 'run':
                        result = asyncio.run(run_path(WorkflowRuntime(), project, 'tick', {}, folder))
                        self.assertEqual((result['status'], result['output']), ('completed', {'n': 42}), result)
                        event = result['activities']['start']
                    elif path == 'debug':
                        async def listen():
                            manager = DebugManager(WorkflowRuntime())
                            view = manager.start(project, 'tick', {}, {}, properties_of(project), [], 'local')
                            self.assertEqual(view['status'], 'listening')
                            view = await manager.trigger_event(view['sessionId'], json.loads(json.dumps(event)))
                            return view
                        view = asyncio.run(listen())
                        record = view['taskOutputs']['tick']
                        self.assertEqual(record.get('output'), {'n': 42}, view['logs'][-5:])
                        self.assertFalse([item for item in view['logs'] if item.get('level') == 'ERROR'])
                    else:
                        write_files(folder, export_files(project))
                        EXPORTED[str(folder)] = set(export_files(project))
                        process = start_engine(folder)
                        _out, err = process.communicate(timeout=120)
                        self.assertEqual(process.returncode, 0, err[-3000:])
                        self.assertIn('Job completed: tick', err)
                effects[path] = side_effects(folder)
        self.assertEqual(effects['run']['out/started.txt'], 'tick 42 emea local')
        self.assertEqual(effects['debug'], effects['run'])
        self.assertEqual(effects['engine'], effects['run'])


class EngineShutdown(unittest.TestCase):
    """The engine's main loop stops intake on SIGTERM / Ctrl+Break and lets running jobs finish."""

    def run_until_signalled(self, sleep_ms, grace):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            write_files(folder, export_files(timer_project(sleep_ms)))
            process = start_engine(folder, MINA_DEPLOYMENT_ID='parity', MINA_SHUTDOWN_GRACE_SECONDS=str(grace))
            try:
                deadline = time.monotonic() + 90
                while not (folder / 'out' / 'started.txt').exists():
                    if process.poll() is not None or time.monotonic() > deadline:
                        self.fail('The engine did not start its job: ' + process.communicate(timeout=30)[1][-3000:])
                    time.sleep(.05)
                signalled = time.monotonic()
                process.send_signal(stop_signal())
                _out, err = process.communicate(timeout=90)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
            return process.returncode, time.monotonic() - signalled, (folder / 'out' / 'done.txt').exists(), err

    def test_in_flight_job_finishes_before_the_engine_exits(self):
        code, elapsed, done, err = self.run_until_signalled(1500, 30)
        self.assertEqual(code, 0, err[-3000:])
        self.assertTrue(done, 'the in-flight job was cut off')
        self.assertIn('Shutdown requested', err)
        self.assertIn('Shutdown complete', err)
        self.assertLess(elapsed, 30)

    def test_job_still_running_after_the_grace_period_is_cancelled(self):
        code, elapsed, done, err = self.run_until_signalled(60000, 0.5)
        self.assertEqual(code, 0, err[-3000:])
        self.assertFalse(done)
        self.assertIn('Cancelled 1 job(s) still running', err)
        self.assertLess(elapsed, 20)


class DebugEditingParity(unittest.TestCase):
    """Changing a value while paused equals running with that value; mixed stepping equals Continue."""
    maxDiff = None

    def test_set_value_then_continue_equals_run_with_the_edited_input(self):
        async def scenario():
            with tempfile.TemporaryDirectory() as root:
                folder = Path(root)
                project = family_project(folder)
                expected = await run_path(WorkflowRuntime(), project, 'mapping',
                                          {'a': '1.5', 'name': 'Ana', 'code': 'S', 'price': '3.14159'}, folder)
                manager = DebugManager(WorkflowRuntime())
                view = manager.start(project, 'mapping', {'a': '1.5', 'name': 'zoë', 'code': 'G', 'price': '3.14159'},
                                     {item.id: item for item in project.resources}, properties_of(project), ['map'], 'local')
                session = view['sessionId']
                while view['status'] != 'paused' or manager.current_activity(manager.sessions[session]).id != 'map':
                    view = await manager.action(session, 'continue')
                await manager.action(session, 'set_value', {'path': 'input.name', 'value': 'Ana'})
                await manager.action(session, 'set_value', {'path': 'input.code', 'value': 'S'})
                view = await manager.action(session, 'continue')
                return expected, view

        expected, view = asyncio.run(scenario())
        self.assertEqual(view['status'], 'completed')
        self.assertEqual(normalize(view['output'], Path('.')), expected['output'])
        self.assertEqual(expected['output']['greeting'], 'Hello Ana')
        self.assertEqual(expected['output']['tier'], 'Silver')

    def test_stepping_part_way_then_continuing_equals_run(self):
        async def scenario():
            with tempfile.TemporaryDirectory() as root:
                folder = Path(root)
                project = family_project(folder)
                payload = {'items': [4, 5, 6]}
                expected = await run_path(WorkflowRuntime(), project, 'loops', payload, folder)
                outcomes = []
                for pattern in (['step_in'] * 5, ['step_over', 'step_in', 'step_in', 'step_out'] * 2, ['step_in'] * 9):
                    manager = DebugManager(WorkflowRuntime())
                    view = manager.start(project, 'loops', payload, {}, properties_of(project), [], 'local')
                    session = view['sessionId']
                    for action in pattern:
                        if view['status'] != 'paused':
                            break
                        try:
                            view = await manager.action(session, action)
                        except ValueError:
                            pass  # an action that does not apply here (step out at the top level)
                    while view['status'] not in ('completed', 'failed', 'stopped'):
                        view = await manager.action(session, 'continue')
                    fault = next((item['message'] for item in reversed(view['logs'])
                                  if item.get('level') == 'ERROR' and not item.get('kind')), None)
                    outcomes.append(observe(view['status'], view['output'], view['taskOutputs'], view['logs'],
                                            'loops', fault, folder))
                return expected, outcomes

        expected, outcomes = asyncio.run(scenario())
        self.assertEqual(expected['output'], {'total': 15, 'doubled': '8,10,12,'})
        for outcome in outcomes:
            self.assertEqual(outcome, expected)


def perf_project():
    loop = task('loop', [act('start', 'start'), assign('sum', 'total', 'add(${vars.total}, ${vars.currentElement})'),
                         act('end', 'end', inputMappings={'total': '${vars.total}'})],
                chain('start', 'sum', 'end'), task_variables=[TaskVariable(name='total', data_type='integer', value=0)],
                groups=[GroupDefinition(id='each', type='for_each', name='Each', member_activity_ids=['sum'],
                                        config={'source': '${input.items}'})])
    mapping = task('mapping', [act('start', 'start'),
                               act('map', 'mapper', mappings=[
                                   {'target': 'lines', 'operator': 'for-each', 'source': '${input.orders}'},
                                   {'target': 'lines.id', 'source': '${input.orders.id}', 'functions': ['upperCase']},
                                   {'target': 'lines.amount', 'source': 'number(${input.orders.amount})'},
                                   {'target': 'lines.n', 'source': 'position()'},
                                   {'target': 'count', 'source': 'count(${input.orders})'}]),
                               act('end', 'end', inputMappings={'count': '${activities.map.output.count}',
                                                                'last': '${activities.map.output.lines[5000]}'})],
                   chain('start', 'map', 'end'))
    return Project(id='perf', name='Perf', tasks=[loop, mapping], active_environment='local')


LOOP_ITERATIONS = 9000  # below the for each default maxIterations (10000)
PERF_CASES = [('loop', {'items': list(range(LOOP_ITERATIONS))}),
              ('mapping', {'orders': [{'id': f'o-{index}', 'amount': f'{index}.25'} for index in range(5000)]})]


class PerformanceParity(unittest.TestCase):
    """A long loop and a large mapping: same results, no pathological slowdown, bounded Debug memory."""

    def test_long_loop_and_large_mapping_run_and_export_agree_without_slowdown(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            with isolated(folder):
                async def studio():
                    runtime, timings, results = WorkflowRuntime(), {}, []
                    for task_id, payload in PERF_CASES:
                        started = time.perf_counter()
                        results.append(await run_path(runtime, perf_project(), task_id, payload, folder))
                        timings[task_id] = time.perf_counter() - started
                    started = time.perf_counter()
                    debugged, _ = await debug_path(DebugManager(WorkflowRuntime()), perf_project(), 'loop',
                                                   PERF_CASES[0][1], folder, 'continue')
                    timings['debug'] = time.perf_counter() - started
                    return results, debugged, timings

                ran, debugged, timings = asyncio.run(studio())
                started = time.perf_counter()
                exported = export_path(perf_project(), PERF_CASES, folder)
                timings['export'] = time.perf_counter() - started
        self.assertEqual(ran[0]['output'], {'total': LOOP_ITERATIONS * (LOOP_ITERATIONS - 1) // 2})
        self.assertEqual(ran[1]['output'], {'count': 5000, 'last': {'id': 'O-4999', 'amount': {'$decimal': '4999.25'}
                                                                    if isinstance(ran[1]['output']['last']['amount'], dict)
                                                                    else 4999.25, 'n': 5000}})
        self.assertEqual(exported, ran)
        self.assertEqual(debugged, ran[0])
        studio_seconds = timings['loop'] + timings['mapping']
        # The export includes interpreter start-up and import of the engine; both must stay
        # proportional to Run, not grow per iteration.
        self.assertLess(timings['export'], 4 * studio_seconds + 15, timings)
        self.assertLess(timings['debug'], 6 * timings['loop'] + 10, timings)

    def test_debug_memory_stays_bounded_on_long_loops(self):
        async def retained(iterations):
            import gc
            manager = DebugManager(WorkflowRuntime())
            gc.collect()
            tracemalloc.start()
            try:
                base = tracemalloc.get_traced_memory()[0]
                view = manager.start(perf_project(), 'loop', {'items': list(range(iterations))}, {}, {}, ['sum'], 'local',
                                     capture_trace=True)
                session = view['sessionId']
                view = await manager.action(session, 'continue')  # first breakpoint hit
                view = await manager.action(session, 'continue_without_breakpoints')
                gc.collect()
                used = tracemalloc.get_traced_memory()[0] - base
            finally:
                tracemalloc.stop()
            state = manager.sessions[session]
            self.assertEqual(view['status'], 'completed')
            self.assertLessEqual(len(state['logs']), manager.log_limit)
            self.assertLessEqual(len(state['trace'].events), manager.trace_limit)
            return used

        small, large = asyncio.run(retained(1500)), asyncio.run(retained(LOOP_ITERATIONS))
        # Six times the iterations must not keep six times the memory: logs and
        # trace are ring buffers, so the retained session size levels off.
        self.assertLess(large, 3 * small + 8_000_000, (small, large))


class DeploymentSecrets(unittest.TestCase):
    """The deployment archive never carries secret values; the engine receives them at start-up."""

    def test_archive_omits_secret_values_and_the_engine_resolves_supplied_ones(self):
        import io
        import zipfile
        from app.main import build_deployment_archive
        secret_property, inline_password = 'Pr0p-Secret-55', 'Inline-Pw-77'
        flow = task('main', [act('start', 'start'),
                             act('end', 'end', inputMappings={'secret': '${properties.db.password}',
                                                              'region': '${properties.app.region}'})],
                    chain('start', 'end'))
        project = Project(id='secrets', name='Secrets', tasks=[flow], active_environment='qa',
                          resources=[SharedResource(id='db', type='jdbc', name='DB',
                                                    config={'driver': 'sqlite', 'url': 'x.db', 'password': inline_password})],
                          properties={'qa': [EnvironmentProperty(key='db.password', value=secret_property, data_type='password'),
                                             EnvironmentProperty(key='app.region', value='emea')]})
        body = build_deployment_archive(project, 'on-prem', ['qa'], None, 'python-engine', set())[0]
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            if body[:2] == b'PK':
                with zipfile.ZipFile(io.BytesIO(body)) as archive:
                    members = {name: archive.read(name) for name in archive.namelist() if not name.endswith('/')}
            else:
                import tarfile
                with tarfile.open(fileobj=io.BytesIO(body)) as archive:
                    members = {item.name: archive.extractfile(item).read() for item in archive.getmembers() if item.isfile()}
            for name, content in members.items():
                for secret in (secret_property, inline_password):
                    self.assertNotIn(secret.encode(), content, f'{secret} is embedded in {name}')
            required = json.dumps({name: json.loads(content) for name, content in members.items()
                                   if name.endswith(('secrets.required.json', 'manifest.json'))})
            self.assertIn('db.password', required, sorted(members))
            prefix = next(name.rpartition('run.py')[0] for name in members if name.endswith('run.py'))
            for name, content in members.items():
                if name.startswith(prefix):
                    target = folder / name[len(prefix):]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
            completed = subprocess.run([sys.executable, '-E', 'run.py', '--task', 'main', '--environment', 'qa'], cwd=folder,
                                       capture_output=True, text=True, encoding='utf-8', timeout=180,
                                       env=clean_environment(folder, MINA_SECRET_VALUES=json.dumps({'db.password': secret_property})))
            self.assertEqual(completed.returncode, 0, completed.stderr[-3000:])
            self.assertEqual(json.loads(completed.stdout.strip().splitlines()[-1]), {'secret': secret_property, 'region': 'emea'})
            self.assertNotIn(secret_property, completed.stderr)


if __name__ == '__main__':
    unittest.main()
