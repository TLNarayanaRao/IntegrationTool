"""Business-key index of the Insight hub execution explorer.

Tasks can declare tracked fields (``orderNumber`` = ``${input.order.id}``).
Workers write their values on each job's lifecycle log entry; the activity
timing collectors ship them as ``tracked`` events (:mod:`business_key_wire`)
and :func:`insert` stores one row per field in the ``business_keys`` table of
the activity-metrics store, in the same transaction and under the same
collection intervals as the activity timings. Rows are pruned with the timings
(``MINA_ADMIN_ACTIVITY_METRICS_RETENTION_DAYS``) and removed with a deleted
deployment, so storage is bounded like the rest of the telemetry: at most
``MAX_FIELDS`` fields of at most ``MAX_VALUE_CHARS`` characters per job.

Masked fields are stored as a SHA-256 digest plus the last four characters;
they are found by an exact value only (the search text is hashed the same way
as the engine does). Failed jobs captured by the Python engine carry the same
fields, so they are searchable even when activity timing is off.

Search is team scoped by the caller: :func:`matching_pairs` only ever sees
the deployment ids the route already filtered by visibility.
"""
from __future__ import annotations

import hashlib
from typing import Any, Iterable

from .business_key_wire import MAX_FIELDS, MAX_VALUE_CHARS, tracked

MAX_MATCHES = 1000
MAX_KEY_CHARS = 64
CHUNK = 400

SCHEMA = '''
CREATE TABLE IF NOT EXISTS business_keys (
    id INTEGER PRIMARY KEY, deployment TEXT NOT NULL, time TEXT NOT NULL, instance TEXT NOT NULL,
    task TEXT NOT NULL, correlation TEXT NOT NULL, name TEXT NOT NULL, name_fold TEXT NOT NULL,
    value TEXT NOT NULL, value_fold TEXT NOT NULL, hash TEXT NOT NULL, masked INTEGER NOT NULL,
    truncated INTEGER NOT NULL, failed INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS business_keys_value ON business_keys (value_fold);
CREATE INDEX IF NOT EXISTS business_keys_hash ON business_keys (hash);
CREATE INDEX IF NOT EXISTS business_keys_name ON business_keys (name_fold, deployment);
CREATE INDEX IF NOT EXISTS business_keys_job ON business_keys (deployment, correlation);
CREATE INDEX IF NOT EXISTS business_keys_time ON business_keys (time);
'''


def digest(value: str) -> str:
    """Same digest as the engine (backend/app/tracked_fields.py) for masked values."""
    return hashlib.sha256(str(value).strip().encode('utf-8')).hexdigest()


def like_prefix(value: str) -> str:
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


# ------------------------------------------------------------------ storage

def insert(conn, deployment: str, instance: str, events: Iterable[dict[str, Any]]) -> int:
    """Store the fields of ``tracked`` events inside an open ingest transaction."""
    rows = []
    for raw in events:
        # Agents are untrusted: re-validate the event, its time, correlation and fields.
        event = tracked(raw) if isinstance(raw, dict) and raw.get('kind') == 'tracked' else None
        if event is None:
            continue
        for field in event['fields'][:MAX_FIELDS]:
            masked = bool(field.get('masked'))
            value = field['value']
            rows.append((deployment, event['time'], instance, str(event.get('taskId') or '')[:250],
                         str(event['correlationId'])[:250], field['name'], field['name'].casefold(), value,
                         '' if masked else value.casefold(), field['hash'] if masked else digest(value),
                         int(masked), int(bool(field.get('truncated'))), int(bool(event.get('failed'))),
                         deployment, event['time'], event['time']))
    if rows:
        conn.executemany('''INSERT INTO business_keys
            (deployment,time,instance,task,correlation,name,name_fold,value,value_fold,hash,masked,truncated,failed)
            SELECT ?,?,?,?,?,?,?,?,?,?,?,?,? WHERE EXISTS (
            SELECT 1 FROM collection WHERE deployment=? AND started<=? AND (stopped IS NULL OR stopped>?))''', rows)
    return len(rows)


def prune(conn, cutoff: str, batch: int) -> int:
    return conn.execute('DELETE FROM business_keys WHERE id IN (SELECT id FROM business_keys WHERE time<? LIMIT ?)',
                        (cutoff, batch)).rowcount


def purge(conn, deployment: str) -> None:
    conn.execute('DELETE FROM business_keys WHERE deployment=?', (deployment,))


# ------------------------------------------------------------------- search

def query_terms(key: str | None, value: str | None) -> tuple[str, str, bool] | None:
    """(key, value, prefix) of a business-key search, or None when there is none.

    ``value`` matches exactly (case-insensitive, masked fields by digest); a
    trailing ``*`` matches by prefix (unmasked fields only).
    """
    key = (key or '').strip()
    value = (value or '').strip()
    if len(key) > MAX_KEY_CHARS or len(value) > MAX_VALUE_CHARS + 1:
        raise ValueError(f'key is limited to {MAX_KEY_CHARS} and value to {MAX_VALUE_CHARS} characters')
    if not key and not value:
        return None
    prefix = value.endswith('*')
    if prefix:
        value = value.rstrip('*').strip()
        if not value:
            raise ValueError('Enter at least one character before *')
    return key, value, prefix


def _value_clause(value: str, prefix: bool) -> tuple[str, list[Any]]:
    if prefix:
        return "value_fold LIKE ? ESCAPE '\\'", [like_prefix(value.casefold())]
    return '(value_fold=? OR hash=?)', [value.casefold(), digest(value)]


def matching_pairs(query, deployment_ids: list[str], terms: tuple[str, str, bool], since: str | None = None,
                   until: str | None = None, limit: int = MAX_MATCHES) -> list[tuple[str, str]]:
    """Newest (deployment, correlation) pairs with a field matching ``terms``.

    ``query(sql, values)`` is the read-only store query of prod_common.
    """
    if not deployment_ids:
        return []
    key, value, prefix = terms
    marks = ','.join('?' for _ in deployment_ids)
    clause, values = f'deployment IN ({marks})', list(deployment_ids)
    if key:
        clause += ' AND name_fold=?'
        values.append(key.casefold())
    if value:
        text, extra = _value_clause(value, prefix)
        clause += f' AND {text}'
        values.extend(extra)
    if since:
        clause += ' AND time>=?'
        values.append(since)
    if until:
        clause += ' AND time<?'
        values.append(until)
    rows = query(f'SELECT deployment, correlation, max(time) FROM business_keys WHERE {clause} '
                 f'GROUP BY deployment, correlation ORDER BY max(time) DESC LIMIT {int(max(1, min(limit, MAX_MATCHES)))}', values)
    return [(str(row[0]), str(row[1])) for row in rows]


def fields_for(query, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Recorded fields per (deployment, correlation); the newest value of a task's field wins."""
    keys = list(dict.fromkeys(pairs))
    output: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for start in range(0, len(keys), CHUNK):
        chunk = keys[start:start + CHUNK]
        condition = ' OR '.join('(deployment=? AND correlation=?)' for _ in chunk)
        rows = query(f'SELECT deployment, correlation, task, name, value, masked, truncated, time FROM business_keys '
                     f'WHERE {condition} ORDER BY time DESC, id DESC LIMIT 20000', [part for pair in chunk for part in pair])
        seen: set[tuple[str, str, str, str]] = set()
        for deployment, correlation, task, name, value, masked, truncated, time in rows:
            marker = (deployment, correlation, task, name.casefold())
            if marker in seen:
                continue
            seen.add(marker)
            entry = {'name': name, 'value': value, 'taskId': task, 'time': time}
            if masked:
                entry['masked'] = True
            if truncated:
                entry['truncated'] = True
            bucket = output.setdefault((deployment, correlation), [])
            if len(bucket) < MAX_FIELDS * 3:
                bucket.append(entry)
    for bucket in output.values():
        bucket.sort(key=lambda item: (item['taskId'], item['name'].casefold()))
    return output


def job_fields(job: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The tracked fields stored on a failed-job record (without the digest)."""
    values = []
    for field in (job or {}).get('trackedFields') or []:
        if isinstance(field, dict) and field.get('name'):
            values.append({key: field[key] for key in ('name', 'value', 'masked', 'truncated') if key in field})
    return values


def job_matches(job: dict[str, Any], terms: tuple[str, str, bool]) -> bool:
    key, value, prefix = terms
    for field in (job or {}).get('trackedFields') or []:
        if not isinstance(field, dict) or (key and str(field.get('name') or '').casefold() != key.casefold()):
            continue
        if not value:
            return True
        stored = str(field.get('value') or '')
        if field.get('masked'):
            if not prefix and field.get('hash') == digest(value):
                return True
        elif stored.casefold().startswith(value.casefold()) if prefix else stored.casefold() == value.casefold():
            return True
    return False


def merge(*groups: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fields from the index and failed-job records without duplicates."""
    output, seen = [], set()
    for group in groups:
        for field in group:
            marker = (str(field.get('taskId') or ''), str(field.get('name') or '').casefold(), str(field.get('value') or ''))
            loose = ('', marker[1], marker[2])
            if marker in seen or loose in seen:
                continue
            seen.update({marker, loose})
            output.append(field)
    return output[:MAX_FIELDS * 3]
