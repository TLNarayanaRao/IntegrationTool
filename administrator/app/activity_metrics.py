"""Persistent per-deployment timing reports and idempotent log offsets."""
import csv
import io
import sqlite3
import threading
from contextlib import contextmanager

from .activity_metric_wire import timing
from . import insight_business_keys


_initialize_lock = threading.Lock()
_initialized = set()

SCHEMA = '''
CREATE TABLE IF NOT EXISTS collection (
    deployment TEXT NOT NULL, started TEXT NOT NULL, stopped TEXT,
    PRIMARY KEY (deployment, started)
);
CREATE TABLE IF NOT EXISTS offsets (
    deployment TEXT NOT NULL, source TEXT NOT NULL, position INTEGER NOT NULL,
    PRIMARY KEY (deployment, source)
);
CREATE TABLE IF NOT EXISTS timings (
    id INTEGER PRIMARY KEY, deployment TEXT NOT NULL, time TEXT NOT NULL, instance TEXT NOT NULL,
    task TEXT NOT NULL, activity TEXT NOT NULL, name TEXT NOT NULL, type TEXT NOT NULL,
    operation TEXT NOT NULL, correlation TEXT NOT NULL, failed INTEGER NOT NULL,
    duration REAL NOT NULL
);
-- Holds every column that counting jobs needs, so a report over a busy day does not read the rows themselves.
CREATE INDEX IF NOT EXISTS timings_jobs ON timings (deployment, time, correlation, duration, failed);
DROP INDEX IF EXISTS timings_deployment_time;
CREATE INDEX IF NOT EXISTS timings_deployment_id ON timings (deployment, id);
''' + insight_business_keys.SCHEMA


@contextmanager
def database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with _initialize_lock:
        if path not in _initialized or not path.exists():
            conn = sqlite3.connect(path, timeout=15)
            try:
                conn.execute('PRAGMA journal_mode=WAL')
                conn.executescript(SCHEMA)
                path.chmod(0o600)
            finally:
                conn.close()
            _initialized.add(path)
    conn = sqlite3.connect(path, timeout=15)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def settings(path, deployment):
    if not path.exists():
        return {'enabled': False, 'hasHistory': False}
    with database(path) as conn:
        row = conn.execute('SELECT started, stopped FROM collection WHERE deployment=? ORDER BY started DESC LIMIT 1', (deployment,)).fetchone()
    return {'enabled': bool(row and row[1] is None), 'hasHistory': bool(row),
            **({'enabledSince': row[0], 'disabledAt': row[1]} if row else {})}


def set_enabled(path, deployment, enabled, now):
    with database(path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        active = conn.execute('SELECT 1 FROM collection WHERE deployment=? AND stopped IS NULL', (deployment,)).fetchone()
        if enabled and not active:
            conn.execute('INSERT INTO collection (deployment,started) VALUES (?,?)', (deployment, now))
        elif not enabled and active:
            conn.execute('UPDATE collection SET stopped=? WHERE deployment=? AND stopped IS NULL', (now, deployment))
    return settings(path, deployment)


def history_deployments(path):
    """Deployments that ever collected metrics (settings()['hasHistory'] for all, in one query)."""
    if not path.exists():
        return set()
    with database(path) as conn:
        return {row[0] for row in conn.execute('SELECT DISTINCT deployment FROM collection')}


def offsets(path, deployment):
    if not path.exists():
        return {}
    with database(path) as conn:
        return dict(conn.execute('SELECT source, position FROM offsets WHERE deployment=?', (deployment,)))


def ingest(path, deployment, batch):
    source, instance, start, end = (batch[key] for key in ('source', 'instance', 'start', 'end'))
    events = [event for item in batch['events'] if (event := timing(item))]
    with database(path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        saved = conn.execute('SELECT position FROM offsets WHERE deployment=? AND source=?', (deployment, source)).fetchone()
        position = saved[0] if saved else 0
        if position != start:
            return position
        # Compare timestamps with all enable intervals. A backlog can arrive
        # after collection was paused or after the agent was disconnected.
        rows = [(deployment, event['time'], instance, event['taskId'], event['activityId'], event['activityName'],
                 event['activityType'], event['operation'], event['correlationId'], int(event['level'] == 'ERROR'),
                 event['durationMs'], deployment, event['time'], event['time']) for event in events]
        conn.executemany('''INSERT INTO timings (deployment,time,instance,task,activity,name,type,operation,correlation,failed,duration)
            SELECT ?,?,?,?,?,?,?,?,?,?,? WHERE EXISTS (
            SELECT 1 FROM collection WHERE deployment=? AND started<=? AND (stopped IS NULL OR stopped>?))''', rows)
        # Tracked fields (business keys) of finished jobs: same transaction and collection intervals.
        insight_business_keys.insert(conn, deployment, instance, batch['events'])
        conn.execute('INSERT INTO offsets VALUES (?,?,?) ON CONFLICT(deployment,source) DO UPDATE SET position=excluded.position',
                     (deployment, source, end))
    return end


def where(deployment, start, end):
    clause, values = 'deployment=?', [deployment]
    if start:
        clause += ' AND time>=?'; values.append(start)
    if end:
        clause += ' AND time<?'; values.append(end)
    return clause, values


def summary(path, deployment, start, end):
    clause, values = where(deployment, start, end)
    # One scan: totals are the sum over every group (a separate count(*) query
    # scanned the whole range a second time).
    with database(path) as conn:
        cursor = conn.execute(f'''SELECT task,activity,name,type,operation,count(*),sum(failed),min(duration),avg(duration),max(duration),sum(duration)
            FROM timings WHERE {clause} GROUP BY task,activity,name,type,operation''', values)
        keys = ('taskId','activityId','activityName','activityType','operation','count','failed','minMs','averageMs','maxMs','totalMs')
        activities = [dict(zip(keys, row)) for row in cursor]
    count = sum(row['count'] for row in activities)
    failed = sum(row['failed'] or 0 for row in activities)
    activities.sort(key=lambda row: row['totalMs'] or 0, reverse=True)
    return {'count': count, 'failed': failed, 'activities': activities[:200], 'truncated': len(activities) > 200}


def prune(path, cutoff, batch=50000):
    """Delete timings older than ``cutoff`` (UTC ISO text) in bounded transactions."""
    removed = 0
    while True:
        with database(path) as conn:
            deleted = conn.execute('DELETE FROM timings WHERE id IN (SELECT id FROM timings WHERE time<? LIMIT ?)',
                                   (cutoff, batch)).rowcount
        removed += deleted
        if deleted < batch:
            break
    # Tracked-field (business key) rows follow the same retention.
    while True:
        with database(path) as conn:
            deleted = insight_business_keys.prune(conn, cutoff, batch)
        if deleted < batch:
            return removed


def purge_deployment(path, deployment):
    """Remove every timing, offset and collection interval of a deleted deployment."""
    if not path.exists():
        return
    with database(path) as conn:
        for table in ('timings', 'offsets', 'collection'):
            conn.execute(f'DELETE FROM {table} WHERE deployment=?', (deployment,))
        insight_business_keys.purge(conn, deployment)


def csv_report(path, deployment, start, end):
    clause, values = where(deployment, start, end)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(('UTC time','Instance','Task','Activity','Activity name','Type','Operation','Correlation ID','Failed','Duration ms'))
    yield buffer.getvalue()
    # Bound each read transaction so long exports do not pin the SQLite WAL.
    with database(path) as conn:
        last = conn.execute('SELECT coalesce(max(id),0) FROM timings WHERE deployment=?', (deployment,)).fetchone()[0]
    cursor = 0
    while cursor < last:
        with database(path) as conn:
            rows = conn.execute(f'''SELECT id,time,instance,task,activity,name,type,operation,correlation,failed,duration
                FROM timings INDEXED BY timings_deployment_id WHERE {clause} AND id>? AND id<=? ORDER BY id LIMIT 1000''', [*values, cursor, last]).fetchall()
        if not rows:
            break
        buffer.seek(0); buffer.truncate()
        for row in rows:
            writer.writerow([("'" + value if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')) else value)
                             if isinstance(value, str) else value for value in row[1:]])
        yield buffer.getvalue()
        cursor = rows[-1][0]
