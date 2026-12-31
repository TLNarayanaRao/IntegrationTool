"""Bounded, project-scoped Studio history. Runtime logs and outputs stay separate."""
from .json_exact import dumps_exact

import atexit
import json
import sqlite3
from collections import deque
from contextlib import contextmanager
from threading import RLock
from types import SimpleNamespace

from . import store
from .time_utils import log_timestamp


HISTORY_LIMIT = 50
PATH_LIMIT = 1500
INPUT_LIMIT = 256 * 1024
_MISSING = object()
_lock = RLock()
_connection = None
_database_path = None


def retained_input(value):
    try:
        # Stop as soon as replay becomes ineligible. Avoid building two
        # complete serialized copies of an oversized input on the event loop.
        encoded = bytearray()
        encoder = json.JSONEncoder(ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        for piece in encoder.iterencode(value):
            if len(encoded) + len(piece) > INPUT_LIMIT:
                return _MISSING
            encoded.extend(piece.encode('utf-8', 'backslashreplace'))  # half of an emoji stays as its JSON escape
            if len(encoded) > INPUT_LIMIT:
                return _MISSING
        return json.loads(encoded)
    except (TypeError, ValueError, RecursionError):
        pass
    return _MISSING


@atexit.register
def close():
    global _connection, _database_path
    with _lock:
        if _connection is not None:
            _connection.close()
        _connection = _database_path = None


@contextmanager
def database():
    global _connection, _database_path
    path = store.DATA_DIR / 'execution-history.sqlite3'
    with _lock:
        if _database_path != path:
            close()
            path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(path, timeout=5, check_same_thread=False)
            try:
                db.execute('PRAGMA journal_mode=WAL').fetchone()
                db.execute('PRAGMA synchronous=NORMAL')
                db.execute('''CREATE TABLE IF NOT EXISTS history (
                    seq INTEGER PRIMARY KEY, project TEXT NOT NULL, id TEXT NOT NULL,
                    summary TEXT NOT NULL, detail TEXT NOT NULL, UNIQUE(project, id))''')
                db.execute('CREATE INDEX IF NOT EXISTS history_project_seq ON history(project, seq DESC)')
            except Exception:
                db.close()
                raise
            _connection, _database_path = db, path
        with _connection:
            yield _connection


OUTPUT_ACTIVITY_LIMIT = 16 * 1024
OUTPUT_TOTAL_LIMIT = 512 * 1024
OUTPUT_PREVIEW = 2000


def output_snapshot(task_outputs, names):
    """Capped copy of each activity's last output, for comparing two executions.

    Only kept when the user chose to save input in history: outputs carry the
    same business data. Large outputs keep a text preview; once the total cap is
    reached the remaining activities are counted, not stored.
    """
    activities = {}
    total = omitted = 0
    for task_id, task in (task_outputs or {}).items():
        if task_id not in names or not isinstance(task, dict):
            continue
        for activity_id, record in (task.get('activities') or {}).items():
            if not isinstance(record, dict) or 'output' not in record:
                continue
            try:
                text = json.dumps(record['output'], ensure_ascii=False, sort_keys=True, default=str, allow_nan=False)
            except (TypeError, ValueError, RecursionError):
                text = json.dumps(str(record['output'])[:OUTPUT_PREVIEW])
            size = len(text.encode('utf-8', 'backslashreplace'))
            entry = ({'output': json.loads(text)} if size <= OUTPUT_ACTIVITY_LIMIT
                     else {'truncated': True, 'bytes': size, 'preview': text[:OUTPUT_PREVIEW]})
            cost = min(size, OUTPUT_ACTIVITY_LIMIT)
            if total + cost > OUTPUT_TOTAL_LIMIT:
                omitted += 1
                continue
            total += cost
            activities[json.dumps([task_id, activity_id])] = entry
    return {'activities': activities, 'omitted': omitted}


def save(project_id, summary, events, omitted=0, replay=None, outputs=None):
    summary = {**summary, 'replayAvailable': replay is not None, 'outputsAvailable': outputs is not None}
    detail = {'path': events[-PATH_LIMIT:], 'omitted': omitted + max(0, len(events) - PATH_LIMIT)}
    if replay is not None:
        detail['replay'] = replay
    if outputs is not None:
        detail['outputs'] = outputs
    with database() as db:
        db.execute('INSERT OR IGNORE INTO history(project,id,summary,detail) VALUES (?,?,?,?)',
                   (project_id, summary['id'], dumps_exact(summary), dumps_exact(detail)))
        db.execute('''DELETE FROM history WHERE project=? AND seq < COALESCE(
            (SELECT seq FROM history WHERE project=? ORDER BY seq DESC LIMIT 1 OFFSET ?), 0)''',
                   (project_id, project_id, HISTORY_LIMIT - 1))


def list_executions(project_id):
    with database() as db:
        return [json.loads(row[0]) for row in db.execute('SELECT summary FROM history WHERE project=? ORDER BY seq DESC', (project_id,))]


def get_execution(project_id, execution_id):
    with database() as db:
        row = db.execute('SELECT summary,detail FROM history WHERE project=? AND id=?', (project_id, execution_id)).fetchone()
        return {**json.loads(row[0]), **json.loads(row[1])} if row else None


def delete_project_history(project_id):
    if (store.DATA_DIR / 'execution-history.sqlite3').is_file():
        with database() as db:
            db.execute('DELETE FROM history WHERE project=?', (project_id,))


def replay_input(value, *, enabled, **options):
    # An empty input carries no user data and can always be replayed.
    properties = options.pop('taskProperties', None)
    if not enabled and (value != {} or properties):
        return None
    if properties:
        options['taskProperties'] = retained_input(properties)
        if options['taskProperties'] is _MISSING:
            return None
    snapshot = retained_input(value)
    return None if snapshot is _MISSING else {'input': snapshot, **options}


def labels(project):
    return {task.id: (task.name, {activity.id: activity.name for activity in task.activities})
            for task in project.tasks if not task.library_origin}


def label_event(event, names):
    task_name, activities = names.get(event.get('taskId'), ('', {}))
    target_name = names.get(event.get('targetTaskId'), ('', {}))[0] or activities.get(event.get('targetActivityId'), event.get('targetActivityId'))
    return {**event, 'taskName': task_name, 'activityName': activities.get(event.get('activityId'), event.get('activityId')),
            'targetName': target_name}


def failure_from(logs, names, status):
    # Prefer a visible activity to a generic error. Within the same rank
    # surface the latest failure, not an earlier retry that recovered.
    best = None
    rank = None
    for entry in logs:
        activity = entry.get('kind') == 'activity'
        if entry.get('level') != 'ERROR' or not (activity or status == 'failed'):
            continue
        task_id = entry.get('taskId')
        activity_id = entry.get('runtimeActivityId') or entry.get('activityId')
        if (task_id or activity_id) and task_id not in names:
            continue
        priority = (activity, bool(activity_id), bool(task_id), entry.get('time') or '')
        if rank is None or priority >= rank:
            rank = priority
            best = {'taskId': task_id, 'activityId': activity_id, 'message': str(entry.get('message', 'Execution failed'))[:1000]}
    return label_event(best, names) if best else None


def save_run(project, task, environment, result, replay=None, *, retain_outputs=False):
    names = labels(project)
    retained = deque(maxlen=PATH_LIMIT)
    count = 0
    for entry in sorted(result.logs, key=lambda item: item.get('time') or ''):
        task_id = entry.get('taskId')
        if task_id not in names or entry.get('kind') not in ('activity', 'trace', 'event', 'parallel'):
            continue
        kind = entry['kind']
        if kind == 'activity' and entry.get('durationMs') is None and result.status != 'stopped':
            continue
        count += 1
        retained.append(entry)
    path = []
    for entry in retained:
        kind = entry['kind']
        event = {key: entry[key] for key in ('taskId', 'time', 'transitionId', 'transitionType', 'transitionLabel', 'targetActivityId', 'runId', 'durationMs') if key in entry}
        event.update(kind=kind, activityId=entry.get('runtimeActivityId') or entry.get('activityId'),
                     outcome='failed' if entry.get('level') == 'ERROR' else
                     ('started' if entry.get('durationMs') is None else 'completed') if kind == 'activity' else entry.get('route'))
        path.append(label_event(event, names))
    tracked = getattr(result, 'tracked_fields', None)
    save(project.id, {'id': result.run_id, 'mode': 'run', 'status': result.status, 'taskId': task.id,
                      'taskName': task.name, 'environment': environment, 'startedAt': result.started_at,
                      'endedAt': result.ended_at, 'failure': failure_from(result.logs, names, result.status),
                      **({'trackedFields': tracked} if tracked else {})}, path, omitted=count - len(path), replay=replay,
         outputs=output_snapshot(getattr(result, 'task_outputs', None), names) if retain_outputs else None)


def save_stopped_run(project, task, environment, capture, replay, *, retain_outputs=False):
    if capture:
        save_run(project, task, environment, SimpleNamespace(**capture, status='stopped', ended_at=log_timestamp()), replay,
                 retain_outputs=retain_outputs)


def save_debug(state):
    project = state['project']
    names = labels(project)
    task_id = state['entryTaskId']
    trace = state['trace']
    keys = ('sequence', 'kind', 'taskId', 'activityId', 'targetActivityId', 'targetTaskId', 'transitionId', 'transitionType',
            'transitionLabel', 'threadId', 'targetThreadId', 'job', 'outcome', 'durationMs', 'elapsedMs', 'groups', 'reason')
    retained = deque(maxlen=PATH_LIMIT)
    visible_count = 0
    for event in trace.events:
        if event['taskId'] in names:
            visible_count += 1
            retained.append(event)
    path = [label_event({key: event[key] for key in keys if key in event}, names) for event in retained]
    save(project.id, {'id': state['id'], 'mode': 'debug', 'status': state['status'],
                      'taskId': task_id, 'taskName': names.get(task_id, (task_id, {}))[0],
                      'environment': state['environment'], 'startedAt': trace.started_at, 'endedAt': log_timestamp(),
                      'traceDisabled': not trace.capture, 'failure': failure_from(state['logs'], names, state['status']),
                      **({'trackedFields': state['trackedFields']} if state.get('trackedFields') else {})},
         path, trace.sequence - len(trace.events) + visible_count - len(retained), replay=None if state['listenerMode'] else state.get('historyReplay'),
         outputs=output_snapshot((state.get('executionState') or {}).get('tasks'), names) if state.get('historyOutputs') else None)
