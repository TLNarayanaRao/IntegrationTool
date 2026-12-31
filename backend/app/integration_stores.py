"""Message stores, change detection and golden records kept on the runtime host.

* **Store and forward.** ``store_message`` keeps a message in a named store.
  ``take_message`` claims the next one and ``settle_message`` reports the
  delivery. A failed delivery is retried later; after the last attempt the
  store is paused, or the message is dropped or moved to a fail store.
* **Find changes.** ``find_changes`` compares records with those kept from the
  last confirmed run. ``confirm_changes`` keeps the new records, so a job that
  fails in between reports the same changes again.
* **Golden records.** ``golden_match`` links source records to one golden
  record per real-world entity, using ordered match rules. Records that cannot
  be decided wait in quarantine for a person (Control Plane, Data stewardship).

Everything is scoped to one application and environment and kept in one SQLite
file (``MINA_INTEGRATION_STORES_FILE``, default ``integration-stores.sqlite3``
in the MINA data folder). Runtime instances on one host share it; instances on
different hosts do not.
"""
from __future__ import annotations

import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .faults import RuntimeFault
from .json_exact import dumps_exact, loads_exact
from .record_tools import keyed, same

MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_RECORDS = 200_000
MAX_SNAPSHOT_BYTES = 256 * 1024 * 1024
MAX_GOLDEN_BYTES = 256 * 1024
ACTIONS = ('deactivate', 'drop', 'move')
CONTROL_ACTIONS = ('overview', 'browse', 'redeliver', 'drop', 'activate', 'deactivate',
                   'golden', 'quarantine', 'approve', 'link', 'reject', 'merge')

_SCHEMA = (
    'CREATE TABLE IF NOT EXISTS stores (scope TEXT, store TEXT, active INTEGER NOT NULL DEFAULT 1, max_attempts INTEGER, '
    'action TEXT, fail_store TEXT, reason TEXT NOT NULL DEFAULT \'\', updated REAL, PRIMARY KEY(scope,store))',
    'CREATE TABLE IF NOT EXISTS stored_messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, store TEXT, id TEXT UNIQUE, '
    'message_key TEXT, attempts INTEGER NOT NULL DEFAULT 0, token TEXT NOT NULL DEFAULT \'\', due REAL NOT NULL DEFAULT 0, '
    'payload TEXT, headers TEXT, error TEXT NOT NULL DEFAULT \'\', origin TEXT NOT NULL DEFAULT \'\', created REAL, updated REAL)',
    'CREATE INDEX IF NOT EXISTS stored_order ON stored_messages(scope,store,seq)',
    'CREATE INDEX IF NOT EXISTS stored_key ON stored_messages(scope,store,message_key)',
    'CREATE TABLE IF NOT EXISTS snapshots (scope TEXT, profile TEXT, record_key TEXT, body TEXT, PRIMARY KEY(scope,profile,record_key))',
    'CREATE TABLE IF NOT EXISTS snapshot_state (scope TEXT, profile TEXT, confirmed REAL, token TEXT, PRIMARY KEY(scope,profile))',
    'CREATE TABLE IF NOT EXISTS snapshot_pending (scope TEXT, profile TEXT, record_key TEXT, body TEXT, PRIMARY KEY(scope,profile,record_key))',
    'CREATE TABLE IF NOT EXISTS golden (scope TEXT, domain TEXT, id TEXT, body TEXT, version INTEGER, created REAL, updated REAL, '
    'PRIMARY KEY(scope,domain,id))',
    'CREATE TABLE IF NOT EXISTS golden_links (scope TEXT, domain TEXT, source TEXT, source_id TEXT, golden_id TEXT, updated REAL, '
    'PRIMARY KEY(scope,domain,source,source_id))',
    'CREATE INDEX IF NOT EXISTS golden_link_target ON golden_links(scope,domain,golden_id)',
    'CREATE TABLE IF NOT EXISTS golden_rules (scope TEXT, domain TEXT, rules TEXT, PRIMARY KEY(scope,domain))',
    'CREATE TABLE IF NOT EXISTS golden_index (scope TEXT, domain TEXT, rule TEXT, value TEXT, golden_id TEXT, '
    'PRIMARY KEY(scope,domain,rule,value,golden_id))',
    'CREATE INDEX IF NOT EXISTS golden_index_target ON golden_index(scope,domain,golden_id)',
    'CREATE TABLE IF NOT EXISTS golden_quarantine (id TEXT PRIMARY KEY, scope TEXT, domain TEXT, source TEXT, source_id TEXT, body TEXT, '
    'reason TEXT, candidates TEXT, mode TEXT, created REAL, UNIQUE(scope,domain,source,source_id))',
)


class StoreFault(RuntimeFault):
    def __init__(self, message, fault_type, details=None):
        super().__init__(message, fault_type=fault_type, details=details or {})


def state_file() -> Path:
    default = Path(os.environ.get('MINA_DATA_DIR') or Path.home() / '.mina') / 'integration-stores.sqlite3'
    return Path(os.environ.get('MINA_INTEGRATION_STORES_FILE') or default).expanduser()


def scope_of(project_id, environment) -> str:
    return f'{project_id or "application"}\x1f{environment or "local"}'


@contextmanager
def _database(write=True):
    path = state_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=15, isolation_level=None)
    except (OSError, sqlite3.Error) as error:
        raise StoreFault(f'The integration store file is unavailable: {error}', 'STORE_UNAVAILABLE') from error
    try:
        db.execute('PRAGMA busy_timeout=15000')
        for statement in _SCHEMA:
            db.execute(statement)
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield db
        db.execute('COMMIT')
    except sqlite3.Error as error:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise StoreFault(f'The integration store file could not be read or written: {error}', 'STORE_UNAVAILABLE') from error
    except BaseException:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.close()


def _iso(value):
    return None if not value else datetime.fromtimestamp(value, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _invalid(message, kind='STORE_CONFIGURATION'):
    raise StoreFault(message, kind)


def _text(value, label, kind='STORE_CONFIGURATION', limit=200, required=True):
    text = '' if value is None or isinstance(value, (dict, list)) else str(value).strip()
    if required and not text:
        _invalid(f'{label} is required', kind)
    if len(text) > limit or '\x00' in text:
        _invalid(f'{label} must be text of at most {limit} characters', kind)
    return text


def _number(cfg, key, default, minimum, maximum, whole=False, kind='STORE_CONFIGURATION'):
    raw = cfg.get(key)
    if raw in (None, ''):
        return default
    try:
        value = float(raw)
        if isinstance(raw, bool) or not math.isfinite(value) or not minimum <= value <= maximum or whole and not value.is_integer():
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        _invalid(f'{key} must be {"a whole number" if whole else "a number"} between {minimum} and {maximum}', kind)
    return int(value) if whole else value


def _flag(value, default=False):
    return default if value in (None, '') else str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _encode(value, limit, label, kind):
    try:
        body = dumps_exact(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        size = len(body.encode('utf-8'))
    except (TypeError, ValueError, RecursionError, UnicodeError):
        _invalid(f'{label} must be valid JSON', kind)
    if size > limit:
        _invalid(f'{label} is {size} bytes; at most {limit} are allowed', kind)
    return body


# ------------------------------------------------------------- message stores

def _store_row(db, scope, store):
    row = db.execute('SELECT active,max_attempts,action,fail_store,reason FROM stores WHERE scope=? AND store=?', (scope, store)).fetchone()
    if row is None:
        db.execute('INSERT INTO stores(scope,store,active,max_attempts,action,fail_store,updated) VALUES (?,?,1,4,?,?,?)',
                   (scope, store, 'deactivate', '', time.time()))
        return True, 4, 'deactivate', '', ''
    return bool(row[0]), int(row[1] or 4), row[2] or 'deactivate', row[3] or '', row[4]


def _waiting(db, scope, store):
    return db.execute('SELECT COUNT(*) FROM stored_messages WHERE scope=? AND store=?', (scope, store)).fetchone()[0]


def store_message(scope, cfg, payload):
    store = _text(cfg.get('storeName'), 'Message store')
    key = _text(cfg.get('messageKey'), 'Message key', limit=512, required=False)
    headers = cfg.get('headers')
    if headers not in (None, '') and not isinstance(headers, dict):
        _invalid('Headers must be an object')
    limit = _number(cfg, 'maxMessages', 10_000, 1, 1_000_000, whole=True)
    body = _encode(payload, MAX_PAYLOAD_BYTES, 'The stored message', 'STORE_CONFIGURATION')
    header_text = _encode(headers or {}, 256 * 1024, 'Headers', 'STORE_CONFIGURATION')
    now = time.time()
    with _database() as db:
        _store_row(db, scope, store)
        if key and _flag(cfg.get('uniqueKey')):
            row = db.execute('SELECT id FROM stored_messages WHERE scope=? AND store=? AND message_key=?', (scope, store, key)).fetchone()
            if row:
                return {'stored': False, 'duplicate': True, 'messageId': row[0], 'messageKey': key, 'storeName': store,
                        'waiting': _waiting(db, scope, store)}
        waiting = _waiting(db, scope, store)
        if waiting >= limit:
            raise StoreFault(f'Message store {store} already holds {waiting} messages', 'STORE_FULL', {'storeName': store, 'waiting': waiting})
        identity = str(uuid.uuid4())
        db.execute('INSERT INTO stored_messages(scope,store,id,message_key,payload,headers,created,updated) VALUES (?,?,?,?,?,?,?,?)',
                   (scope, store, identity, key, body, header_text, now, now))
        return {'stored': True, 'duplicate': False, 'messageId': identity, 'messageKey': key, 'storeName': store, 'waiting': waiting + 1}


def _policy(cfg):
    action = str(cfg.get('failAction') or 'deactivate')
    if action not in ACTIONS:
        _invalid('After the last attempt must be deactivate, drop or move')
    store = _text(cfg.get('storeName'), 'Message store')
    fail_store = _text(cfg.get('failStore'), 'Fail store', required=action == 'move')
    if action == 'move' and fail_store == store:
        _invalid('The fail store must be a different store')
    return store, _number(cfg, 'maxAttempts', 4, 1, 1000, whole=True), action, fail_store


def _exhausted(db, scope, store, row_id, action, fail_store, error, now):
    """Apply the last-attempt action. Returns the settlement status."""
    if action == 'drop':
        db.execute('DELETE FROM stored_messages WHERE id=?', (row_id,))
        return 'dropped'
    if action == 'move':
        _store_row(db, scope, fail_store)
        row = db.execute('SELECT message_key,payload,headers,created FROM stored_messages WHERE id=?', (row_id,)).fetchone()
        # Re-inserted, not updated: the fail store keeps the order in which messages failed.
        db.execute('DELETE FROM stored_messages WHERE id=?', (row_id,))
        db.execute('INSERT INTO stored_messages(scope,store,id,message_key,payload,headers,error,origin,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)',
                   (scope, fail_store, row_id, row[0], row[1], row[2], error, store, row[3], now))
        return 'moved'
    db.execute('UPDATE stored_messages SET token=\'\',due=0,error=?,updated=? WHERE id=?', (error, now, row_id))
    db.execute('UPDATE stores SET active=0,reason=?,updated=? WHERE scope=? AND store=?',
               (f'Paused after the last delivery attempt failed: {error}'[:500], now, scope, store))
    return 'deactivated'


def take_message(scope, cfg):
    store, attempts, action, fail_store = _policy(cfg)
    lease = _number(cfg, 'leaseSeconds', 300, 1, 86_400)
    ordered = _flag(cfg.get('keepOrder'), True)
    now = time.time()
    nothing = {'found': False, 'messageId': None, 'messageKey': None, 'payload': None, 'headers': {}, 'attempt': 0,
               'maxAttempts': attempts, 'lastAttempt': False, 'claimToken': None, 'storeName': store}
    with _database() as db:
        active = _store_row(db, scope, store)[0]
        db.execute('UPDATE stores SET max_attempts=?,action=?,fail_store=? WHERE scope=? AND store=?', (attempts, action, fail_store, scope, store))
        while active:
            row = db.execute('SELECT id,message_key,attempts,token,due,payload,headers FROM stored_messages WHERE scope=? AND store=?'
                             + ('' if ordered else ' AND due<=?') + ' ORDER BY seq LIMIT 1',
                             (scope, store) if ordered else (scope, store, now)).fetchone()
            if row is None or row[4] > now:
                break  # empty, waiting for a retry, or claimed by another job
            if row[2] >= attempts:
                # The job that made the last attempt ended without settling it.
                active = _exhausted(db, scope, store, row[0], action, fail_store,
                                    'The delivery was not settled before its lease ended', now) != 'deactivated'
                continue
            token = str(uuid.uuid4())
            db.execute('UPDATE stored_messages SET token=?,due=?,attempts=attempts+1,updated=? WHERE id=?', (token, now + lease, now, row[0]))
            return {'found': True, 'messageId': row[0], 'messageKey': row[1], 'payload': loads_exact(row[5]), 'headers': loads_exact(row[6]),
                    'attempt': row[2] + 1, 'maxAttempts': attempts, 'lastAttempt': row[2] + 1 >= attempts, 'claimToken': token,
                    'storeName': store, 'active': True, 'waiting': _waiting(db, scope, store)}
        return {**nothing, 'active': active, 'waiting': _waiting(db, scope, store)}


def settle_message(scope, cfg):
    store = _text(cfg.get('storeName'), 'Message store')
    identity = _text(cfg.get('messageId'), 'Message ID')
    token = _text(cfg.get('claimToken'), 'Claim token')
    outcome = str(cfg.get('outcome') or 'delivered')
    if outcome not in ('delivered', 'failed'):
        _invalid('Delivery outcome must be delivered or failed')
    retry = _number(cfg, 'retrySeconds', 30, 0, 604_800)
    now = time.time()
    with _database() as db:
        row = db.execute('SELECT attempts,token FROM stored_messages WHERE scope=? AND store=? AND id=?', (scope, store, identity)).fetchone()
        if row is None or row[1] != token:
            raise StoreFault('The message is no longer claimed by this job: its lease ended or it was already settled', 'STORE_CLAIM_LOST',
                             {'storeName': store, 'messageId': identity})
        active, attempts, action, fail_store, _reason = _store_row(db, scope, store)
        due = None
        if outcome == 'delivered':
            db.execute('DELETE FROM stored_messages WHERE id=?', (identity,))
            status = 'delivered'
        else:
            error = str(cfg.get('error') or 'Delivery failed')[:4000]
            if row[0] >= attempts:
                status = _exhausted(db, scope, store, identity, action, fail_store, error, now)
                active = active and status != 'deactivated'
            else:
                status, due = 'retry', now + retry
                db.execute('UPDATE stored_messages SET token=\'\',due=?,error=?,updated=? WHERE id=?', (due, error, now, identity))
        return {'status': status, 'messageId': identity, 'attempts': row[0], 'nextAttemptAt': _iso(due), 'storeName': store,
                'active': active, 'waiting': _waiting(db, scope, store)}


# --------------------------------------------------------------- find changes

def _record_key(value):
    return f's:{value}' if isinstance(value, str) else f'n:{value}'


def _field(record, path):
    for part in path.split('.'):
        record = record.get(part) if isinstance(record, dict) else None
    return record


def _fields(value, kind):
    names = value if isinstance(value, list) else re.split(r'[,\n]', str(value or ''))
    names = [str(name).strip() for name in names if str(name).strip()]
    if any(not all(part.strip() for part in name.split('.')) for name in names):
        _invalid('Enter field names such as status or customer.email', kind)
    return names


def find_changes(scope, cfg):
    kind = 'CHANGE_CONFIGURATION'
    profile = _text(cfg.get('changeProfile'), 'Change profile', kind)
    fields = _fields(cfg.get('compareFields'), kind)
    mode = str(cfg.get('confirmMode') or 'confirm')
    if mode not in ('confirm', 'immediate'):
        _invalid('Keep the new records must be confirm or immediate', kind)
    deletes = _flag(cfg.get('reportDeletes'), True)
    records = cfg.get('records')
    if isinstance(records, list) and len(records) > MAX_SNAPSHOT_RECORDS:
        _invalid(f'Find Changes compares at most {MAX_SNAPSHOT_RECORDS} records', kind)
    current, size = {}, 0
    for number, key, row in keyed(records, cfg.get('recordKey') or 'id', 'Records'):
        name = _record_key(key)
        if name in current:
            _invalid(f'Records row {number} has a duplicate key', kind)
        body = _encode(row, MAX_PAYLOAD_BYTES, f'Record {number}', kind)
        size += len(body)
        if size > MAX_SNAPSHOT_BYTES:
            _invalid('The records are too large to keep for the next comparison', kind)
        current[name] = row, body
    token, now = str(uuid.uuid4()), time.time()
    with _database() as db:
        first = db.execute('SELECT confirmed FROM snapshot_state WHERE scope=? AND profile=?', (scope, profile)).fetchone()
        first = first is None or first[0] is None
        previous = dict(db.execute('SELECT record_key,body FROM snapshots WHERE scope=? AND profile=?', (scope, profile)))
        added, updated, changes = [], [], []
        for name, (row, body) in current.items():
            old = previous.pop(name, None)
            if old is None:
                added.append(row)
            elif old == body:
                continue
            else:
                before, after = loads_exact(old), loads_exact(body)  # both as they are stored
                if all(same(_field(before, field), _field(after, field)) for field in fields) if fields else same(before, after):
                    continue
                updated.append({'before': before, 'after': row})
            changes.append((name, body))
        deleted = [loads_exact(body) for body in previous.values()] if deletes else []
        if deletes:
            changes.extend((name, None) for name in previous)
        db.execute('DELETE FROM snapshot_pending WHERE scope=? AND profile=?', (scope, profile))
        db.executemany('INSERT INTO snapshot_pending VALUES (?,?,?,?)', ((scope, profile, name, body) for name, body in changes))
        db.execute('INSERT INTO snapshot_state VALUES (?,?,NULL,?) ON CONFLICT(scope,profile) DO UPDATE SET token=excluded.token', (scope, profile, token))
        if mode == 'immediate':
            _confirm(db, scope, profile, now)
        return {'added': added, 'updated': updated, 'deleted': deleted, 'hasChanges': bool(changes),
                'addedCount': len(added), 'updatedCount': len(updated), 'deletedCount': len(deleted),
                'unchangedCount': len(current) - len(added) - len(updated), 'firstRun': first,
                'changeToken': None if mode == 'immediate' else token}


def _confirm(db, scope, profile, now):
    changed = db.execute('SELECT COUNT(*) FROM snapshot_pending WHERE scope=? AND profile=?', (scope, profile)).fetchone()[0]
    db.execute('DELETE FROM snapshots WHERE scope=? AND profile=? AND record_key IN '
               '(SELECT record_key FROM snapshot_pending WHERE scope=? AND profile=? AND body IS NULL)', (scope, profile, scope, profile))
    db.execute('INSERT OR REPLACE INTO snapshots SELECT scope,profile,record_key,body FROM snapshot_pending '
               'WHERE scope=? AND profile=? AND body IS NOT NULL', (scope, profile))
    db.execute('DELETE FROM snapshot_pending WHERE scope=? AND profile=?', (scope, profile))
    db.execute('UPDATE snapshot_state SET confirmed=?,token=NULL WHERE scope=? AND profile=?', (now, scope, profile))
    return changed


def confirm_changes(scope, cfg):
    kind = 'CHANGE_CONFIGURATION'
    profile = _text(cfg.get('changeProfile'), 'Change profile', kind)
    token = _text(cfg.get('changeToken'), 'Change token', kind)
    now = time.time()
    with _database() as db:
        row = db.execute('SELECT token FROM snapshot_state WHERE scope=? AND profile=?', (scope, profile)).fetchone()
        if row is None or row[0] != token:
            raise StoreFault('These changes were already confirmed, or a later Find Changes replaced them', 'CHANGE_TOKEN_STALE', {'changeProfile': profile})
        return {'confirmed': True, 'changeProfile': profile, 'recordsChanged': _confirm(db, scope, profile, now), 'confirmedAt': _iso(now)}


# ------------------------------------------------------------- golden records

def _match_value(value):
    if value is None or isinstance(value, (dict, list)) or isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        value = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
        if not value.is_finite() or abs(value.adjusted()) > 1000:
            return str(value) if value.is_finite() else None
        text = format(value, 'f')  # exact: normalize() would round after 28 digits
        text = text.rstrip('0').rstrip('.') if '.' in text else text
        return '0' if text == '-0' else text
    return ' '.join(str(value).split()).casefold()


def _rule_value(record, rule):
    values = [_match_value(_field(record, field)) for field in rule.split(',')]
    return None if any(value is None for value in values) else dumps_exact(values, ensure_ascii=False)


def _index_golden(db, scope, domain, rules, golden_id, record):
    db.execute('DELETE FROM golden_index WHERE scope=? AND domain=? AND golden_id=?', (scope, domain, golden_id))
    for rule in rules:
        value = _rule_value(record, rule)
        if value is not None:
            db.execute('INSERT OR IGNORE INTO golden_index VALUES (?,?,?,?,?)', (scope, domain, rule, value, golden_id))


def _domain_rules(db, scope, domain):
    row = db.execute('SELECT rules FROM golden_rules WHERE scope=? AND domain=?', (scope, domain)).fetchone()
    return loads_exact(row[0]) if row else []


def _save_golden(db, scope, domain, golden_id, record, now):
    body = _encode(record, MAX_GOLDEN_BYTES, 'The golden record', 'GOLDEN_CONFIGURATION')
    db.execute('INSERT INTO golden VALUES (?,?,?,?,1,?,?) ON CONFLICT(scope,domain,id) DO UPDATE SET body=excluded.body,'
               'version=golden.version+1,updated=excluded.updated', (scope, domain, golden_id, body, now, now))
    _index_golden(db, scope, domain, _domain_rules(db, scope, domain), golden_id, record)


def _link(db, scope, domain, source, source_id, golden_id, now):
    db.execute('INSERT INTO golden_links VALUES (?,?,?,?,?,?) ON CONFLICT(scope,domain,source,source_id) '
               'DO UPDATE SET golden_id=excluded.golden_id,updated=excluded.updated', (scope, domain, source, source_id, golden_id, now))
    db.execute('DELETE FROM golden_quarantine WHERE scope=? AND domain=? AND source=? AND source_id=?', (scope, domain, source, source_id))


def _golden(db, scope, domain, golden_id):
    return db.execute('SELECT body,version FROM golden WHERE scope=? AND domain=? AND id=?', (scope, domain, golden_id)).fetchone()


def _combine(golden, incoming, mode):
    """latest: filled incoming fields win. fill: only empty golden fields are filled."""
    blank = lambda value: value is None or value == '' or value == [] or value == {}
    result = dict(golden)
    for name, value in incoming.items():
        if not blank(value) and (mode == 'latest' or blank(result.get(name))):
            result[name] = value
    return result


def golden_match(scope, cfg):
    kind = 'GOLDEN_CONFIGURATION'
    domain = _text(cfg.get('goldenDomain'), 'Golden record type', kind)
    source = _text(cfg.get('source'), 'Source system', kind)
    source_id = _text(cfg.get('sourceId'), 'Source record ID', kind, 512)
    record = cfg.get('record')
    if not isinstance(record, dict) or not record:
        _invalid('Map the source record as an object', kind)
    rules = []
    for line in cfg.get('matchRules') if isinstance(cfg.get('matchRules'), list) else str(cfg.get('matchRules') or '').splitlines():
        fields = _fields(line, kind)
        if fields and ','.join(fields) not in rules:
            rules.append(','.join(fields))
    if not rules or len(rules) > 20:
        _invalid('Enter 1 to 20 match rules, one per line, such as email or lastName, birthDate', kind)
    when_new, mode = str(cfg.get('whenNew') or 'create'), str(cfg.get('updateMode') or 'latest')
    if when_new not in ('create', 'approve') or mode not in ('latest', 'fill'):
        _invalid('When no golden record matches must be create or approve; Update must be latest or fill', kind)
    body = _encode(record, MAX_GOLDEN_BYTES, 'The source record', kind)
    now = time.time()

    def output(status, golden_id=None, stored=None, *, rule=None, reason=None, candidates=(), quarantine=None):
        return {'status': status, 'goldenId': golden_id, 'record': loads_exact(stored[0]) if stored else None,
                'version': stored[1] if stored else None, 'matchedRule': rule, 'reason': reason, 'candidates': list(candidates),
                'quarantineId': quarantine}

    with _database() as db:
        if _domain_rules(db, scope, domain) != rules:
            db.execute('INSERT OR REPLACE INTO golden_rules VALUES (?,?,?)', (scope, domain, dumps_exact(rules)))
            for golden_id, stored in db.execute('SELECT id,body FROM golden WHERE scope=? AND domain=?', (scope, domain)).fetchall():
                _index_golden(db, scope, domain, rules, golden_id, loads_exact(stored))

        def quarantine(reason, candidates=()):
            identity = str(uuid.uuid4())
            db.execute('DELETE FROM golden_quarantine WHERE scope=? AND domain=? AND source=? AND source_id=?', (scope, domain, source, source_id))
            db.execute('INSERT INTO golden_quarantine VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (identity, scope, domain, source, source_id, body, reason, dumps_exact(list(candidates)), mode, now))
            return output('quarantined', reason=reason, candidates=candidates, quarantine=identity)

        link = db.execute('SELECT golden_id FROM golden_links WHERE scope=? AND domain=? AND source=? AND source_id=?',
                          (scope, domain, source, source_id)).fetchone()
        golden_id, matched = (link[0] if link else None), None
        if golden_id is None:
            for rule in rules:
                value = _rule_value(record, rule)
                found = [] if value is None else [row[0] for row in db.execute(
                    'SELECT golden_id FROM golden_index WHERE scope=? AND domain=? AND rule=? AND value=? ORDER BY golden_id LIMIT 21',
                    (scope, domain, rule, value))]
                if len(found) > 1:
                    return quarantine('AMBIGUOUS', found[:20])
                if found:
                    golden_id, matched = found[0], rule
                    break
            if golden_id is None:
                if when_new == 'approve':
                    return quarantine('NEEDS_APPROVAL')
                golden_id = str(uuid.uuid4())
                _save_golden(db, scope, domain, golden_id, record, now)
                _link(db, scope, domain, source, source_id, golden_id, now)
                return output('created', golden_id, _golden(db, scope, domain, golden_id))
            if db.execute('SELECT 1 FROM golden_links WHERE scope=? AND domain=? AND golden_id=? AND source=?',
                          (scope, domain, golden_id, source)).fetchone():
                # The same source already has another record for this entity.
                return quarantine('POTENTIAL_DUPLICATE', [golden_id])
        stored = _golden(db, scope, domain, golden_id)
        before = loads_exact(stored[0])
        after = _combine(before, record, mode)
        changed = not same(before, after)
        if changed:
            _save_golden(db, scope, domain, golden_id, after, now)
        _link(db, scope, domain, source, source_id, golden_id, now)
        return output('linked' if link is None else 'updated' if changed else 'unchanged', golden_id,
                      _golden(db, scope, domain, golden_id), rule=matched)


def _sources(db, scope, domain, golden_id):
    return [{'source': row[0], 'sourceId': row[1]} for row in db.execute(
        'SELECT source,source_id FROM golden_links WHERE scope=? AND domain=? AND golden_id=? ORDER BY source,source_id LIMIT 200',
        (scope, domain, golden_id))]


def golden_get(scope, cfg):
    kind = 'GOLDEN_CONFIGURATION'
    domain = _text(cfg.get('goldenDomain'), 'Golden record type', kind)
    golden_id = _text(cfg.get('goldenId'), 'Golden ID', kind, required=False)
    source = _text(cfg.get('source'), 'Source system', kind, required=False)
    source_id = _text(cfg.get('sourceId'), 'Source record ID', kind, 512, required=False)
    if not golden_id and not (source and source_id):
        _invalid('Map a golden ID, or a source system and its record ID', kind)
    with _database(write=False) as db:
        if not golden_id:
            row = db.execute('SELECT golden_id FROM golden_links WHERE scope=? AND domain=? AND source=? AND source_id=?',
                             (scope, domain, source, source_id)).fetchone()
            golden_id = row[0] if row else ''
        stored = _golden(db, scope, domain, golden_id) if golden_id else None
        return {'found': stored is not None, 'goldenId': golden_id if stored else None, 'record': loads_exact(stored[0]) if stored else None,
                'version': stored[1] if stored else None, 'sources': _sources(db, scope, domain, golden_id) if stored else []}


# ---------------------------------------------------------- operator control

def overview(scope):
    """Counts for the Control Plane. No message content."""
    now = time.time()
    if not state_file().exists():
        return {'stores': [], 'golden': []}
    with _database(write=False) as db:
        stores = [{'name': row[0], 'active': bool(row[1]), 'maxAttempts': row[2], 'failAction': row[3], 'failStore': row[4], 'reason': row[5],
                   'waiting': row[6], 'failed': row[7] or 0, 'inDelivery': row[8] or 0, 'oldestAt': _iso(row[9])}
                  for row in db.execute(
                      'SELECT s.store,s.active,s.max_attempts,s.action,s.fail_store,s.reason,COUNT(m.id),SUM(m.error<>\'\'),'
                      'SUM(m.token<>\'\' AND m.due>?),MIN(m.created) FROM stores s LEFT JOIN stored_messages m ON m.scope=s.scope AND m.store=s.store '
                      'WHERE s.scope=? GROUP BY s.store ORDER BY s.store LIMIT 200', (now, scope))]
        quarantine = dict(db.execute('SELECT domain,COUNT(*) FROM golden_quarantine WHERE scope=? GROUP BY domain', (scope,)))
        records = dict(db.execute('SELECT domain,COUNT(*) FROM golden WHERE scope=? GROUP BY domain', (scope,)))
        return {'stores': stores, 'golden': [{'domain': name, 'records': records.get(name, 0), 'quarantined': quarantine.get(name, 0)}
                                             for name in sorted({*records, *quarantine})][:200]}


def _preview(body, limit=2000):
    return body if len(body) <= limit else body[:limit] + '…'


def _page(request):
    return _number(request, 'limit', 50, 1, 100, whole=True), _number(request, 'offset', 0, 0, 10_000_000, whole=True)


def control(scope, request):
    """One operator action from the Control Plane (stores and data stewardship)."""
    action = str(request.get('action') or '')
    if action not in CONTROL_ACTIONS:
        _invalid(f'Unknown store action {action!r}')
    if action == 'overview':
        return overview(scope)
    now = time.time()
    if action in ('golden', 'quarantine', 'approve', 'link', 'reject', 'merge'):
        return _steward(scope, action, request, now)
    store = _text(request.get('storeName'), 'Message store')
    if action == 'browse':
        limit, offset = _page(request)
        with _database(write=False) as db:
            rows = db.execute('SELECT id,message_key,attempts,token,due,payload,error,origin,created,updated FROM stored_messages '
                              'WHERE scope=? AND store=? ORDER BY seq LIMIT ? OFFSET ?', (scope, store, limit, offset)).fetchall()
            return {'total': _waiting(db, scope, store), 'offset': offset, 'items': [
                {'id': row[0], 'messageKey': row[1], 'attempts': row[2],
                 'state': 'in delivery' if row[3] and row[4] > now else 'retry later' if row[4] > now else 'waiting',
                 'nextAttemptAt': _iso(row[4]) if row[4] > now else None, 'preview': _preview(row[5]), 'error': row[6][:500],
                 'origin': row[7], 'storedAt': _iso(row[8]), 'updatedAt': _iso(row[9])} for row in rows]}
    ids = request.get('messageIds') or []
    if not isinstance(ids, list) or len(ids) > 500 or not all(isinstance(value, str) for value in ids):
        _invalid('Choose at most 500 messages')
    with _database() as db:
        if db.execute('SELECT 1 FROM stores WHERE scope=? AND store=?', (scope, store)).fetchone() is None:
            raise StoreFault(f'Message store {store} does not exist', 'STORE_NOT_FOUND')
        if action in ('activate', 'deactivate'):
            db.execute('UPDATE stores SET active=?,reason=?,updated=? WHERE scope=? AND store=?',
                       (action == 'activate', '' if action == 'activate' else 'Paused by an operator', now, scope, store))
            if action == 'activate':  # the message that stopped the store gets a new set of attempts
                db.execute('UPDATE stored_messages SET attempts=0,due=0 WHERE scope=? AND store=? AND token=\'\'', (scope, store))
            return {'storeName': store, 'active': action == 'activate', 'waiting': _waiting(db, scope, store)}
        changed, skipped = 0, 0
        for identity in dict.fromkeys(ids):
            row = db.execute('SELECT token,due,origin,message_key,payload,headers,created FROM stored_messages WHERE scope=? AND store=? AND id=?',
                             (scope, store, identity)).fetchone()
            if row is None or row[0] and row[1] > now:
                skipped += 1  # gone, or being delivered right now
                continue
            if action == 'drop':
                db.execute('DELETE FROM stored_messages WHERE id=?', (identity,))
            elif row[2]:  # from a fail store back to the store it came from
                db.execute('DELETE FROM stored_messages WHERE id=?', (identity,))
                _store_row(db, scope, row[2])
                db.execute('INSERT INTO stored_messages(scope,store,id,message_key,payload,headers,created,updated) VALUES (?,?,?,?,?,?,?,?)',
                           (scope, row[2], identity, row[3], row[4], row[5], row[6], now))
            else:
                db.execute('UPDATE stored_messages SET attempts=0,token=\'\',due=0,updated=? WHERE id=?', (now, identity))
            changed += 1
        return {'storeName': store, 'changed': changed, 'skipped': skipped, 'waiting': _waiting(db, scope, store)}


def _steward(scope, action, request, now):
    kind = 'GOLDEN_CONFIGURATION'
    domain = _text(request.get('goldenDomain'), 'Golden record type', kind)
    if action in ('golden', 'quarantine'):
        limit, offset = _page(request)
        with _database(write=False) as db:
            if action == 'quarantine':
                rows = db.execute('SELECT id,source,source_id,body,reason,candidates,created FROM golden_quarantine WHERE scope=? AND domain=? '
                                  'ORDER BY created,id LIMIT ? OFFSET ?', (scope, domain, limit, offset)).fetchall()
                total = db.execute('SELECT COUNT(*) FROM golden_quarantine WHERE scope=? AND domain=?', (scope, domain)).fetchone()[0]
                return {'total': total, 'offset': offset, 'items': [
                    {'id': row[0], 'source': row[1], 'sourceId': row[2], 'preview': _preview(row[3]), 'reason': row[4], 'createdAt': _iso(row[6]),
                     'candidates': [{'goldenId': value, 'preview': _preview(stored[0], 600)} for value in loads_exact(row[5])[:5]
                                    if (stored := _golden(db, scope, domain, value))]} for row in rows]}
            needle = _text(request.get('q'), 'Search', kind, required=False)
            where, params = 'scope=? AND domain=?', [scope, domain]
            if needle:
                where += (' AND (id=? OR instr(lower(body),lower(?))>0 OR id IN '
                          '(SELECT golden_id FROM golden_links WHERE scope=? AND domain=? AND source_id=?))')
                params += [needle, needle, scope, domain, needle]
            total = db.execute(f'SELECT COUNT(*) FROM golden WHERE {where}', params).fetchone()[0]
            rows = db.execute(f'SELECT id,body,version,updated FROM golden WHERE {where} ORDER BY updated DESC,id LIMIT ? OFFSET ?',
                              (*params, limit, offset)).fetchall()
            return {'total': total, 'offset': offset, 'items': [
                {'goldenId': row[0], 'preview': _preview(row[1]), 'version': row[2], 'updatedAt': _iso(row[3]),
                 'sources': _sources(db, scope, domain, row[0])[:20]} for row in rows]}
    with _database() as db:
        def required(golden_id, label):
            stored = _golden(db, scope, domain, golden_id)
            if stored is None:
                raise StoreFault(f'{label} {golden_id} was not found', 'GOLDEN_NOT_FOUND')
            return loads_exact(stored[0])

        if action == 'merge':
            keep, remove = (_text(request.get(key), label, kind) for key, label in (('goldenId', 'Golden record to keep'), ('mergeGoldenId', 'Golden record to merge')))
            if keep == remove:
                _invalid('Choose two different golden records', kind)
            merged = _combine(required(keep, 'Golden record'), required(remove, 'Golden record'), 'fill')
            db.execute('UPDATE golden_links SET golden_id=?,updated=? WHERE scope=? AND domain=? AND golden_id=?', (keep, now, scope, domain, remove))
            db.execute('DELETE FROM golden WHERE scope=? AND domain=? AND id=?', (scope, domain, remove))
            db.execute('DELETE FROM golden_index WHERE scope=? AND domain=? AND golden_id=?', (scope, domain, remove))
            _save_golden(db, scope, domain, keep, merged, now)
            return {'goldenId': keep, 'merged': remove}
        identity = _text(request.get('quarantineId'), 'Quarantined record', kind)
        row = db.execute('SELECT source,source_id,body,mode FROM golden_quarantine WHERE scope=? AND domain=? AND id=?', (scope, domain, identity)).fetchone()
        if row is None:
            raise StoreFault('The record is no longer in quarantine', 'GOLDEN_NOT_FOUND')
        if action == 'reject':
            db.execute('DELETE FROM golden_quarantine WHERE id=?', (identity,))
            return {'quarantineId': identity, 'rejected': True}
        record = loads_exact(row[2])
        if action == 'approve':
            golden_id = str(uuid.uuid4())
        else:
            golden_id = _text(request.get('goldenId'), 'Golden ID', kind)
            record = _combine(required(golden_id, 'Golden record'), record, row[3])
        _save_golden(db, scope, domain, golden_id, record, now)
        _link(db, scope, domain, row[0], row[1], golden_id, now)
        return {'quarantineId': identity, 'goldenId': golden_id}


def execute(operation, cfg, payload):
    scope = str(cfg.get('_storeScope') or scope_of(None, None))
    if operation == 'store_message':
        return store_message(scope, cfg, payload)
    handler = {'take_message': take_message, 'settle_message': settle_message, 'find_changes': find_changes,
               'confirm_changes': confirm_changes, 'golden_match': golden_match, 'golden_get': golden_get}.get(operation)
    if handler is None:
        _invalid(f'Unknown store operation {operation}')
    return handler(scope, cfg)
