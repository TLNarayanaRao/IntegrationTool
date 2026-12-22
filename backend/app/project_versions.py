"""Local version history of saved Studio projects.

Every successful Studio save records the saved project (the same document the
save returned to Studio, so password properties stay encrypted). Saves that
arrive within ``MINA_PROJECT_VERSION_COALESCE_SECONDS`` of the latest automatic
version replace it, so autosave does not push meaningful versions out of the
retained window. Named checkpoints are never replaced or coalesced. At most
``MINA_PROJECT_VERSION_LIMIT`` versions are kept per project (oldest pruned).

Restoring is done by Studio: it loads a version into the editor (undoable) and
saves it through the normal, revision-checked save path.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from . import store

_lock = RLock()
LABEL_LIMIT = 120


def _setting(name, default):
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def version_limit() -> int:
    return max(1, _setting('MINA_PROJECT_VERSION_LIMIT', 50))


def coalesce_seconds() -> int:
    return _setting('MINA_PROJECT_VERSION_COALESCE_SECONDS', 60)


def close():
    """Kept for symmetry with execution_history; connections are opened per operation."""


@contextmanager
def database():
    # Saves are infrequent, so a short-lived connection keeps the data folder
    # free of open handles (Windows cannot delete or move a folder with one).
    path = store.DATA_DIR / 'project-versions.sqlite3'
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=5)
        try:
            db.execute('''CREATE TABLE IF NOT EXISTS versions (
                seq INTEGER PRIMARY KEY, project TEXT NOT NULL, id TEXT NOT NULL, saved_at REAL NOT NULL,
                label TEXT NOT NULL, pinned INTEGER NOT NULL, digest TEXT NOT NULL, summary TEXT NOT NULL,
                body BLOB NOT NULL, UNIQUE(project, id))''')
            db.execute('CREATE INDEX IF NOT EXISTS versions_project_seq ON versions(project, seq DESC)')
            with db:
                yield db
        finally:
            db.close()


def _encode(document) -> tuple[bytes, str]:
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
    raw = text.encode('utf-8')
    return zlib.compress(raw, 6), hashlib.sha256(raw).hexdigest()


def summarize(document) -> dict:
    tasks = [task for task in document.get('tasks') or [] if isinstance(task, dict) and not task.get('library_origin')]
    return {
        'name': str(document.get('name') or ''),
        'tasks': len(tasks),
        'activities': sum(len(task.get('activities') or []) for task in tasks),
        'connections': len([item for item in document.get('resources') or [] if isinstance(item, dict) and not item.get('library_origin')]),
        'schemas': len([item for item in document.get('schemas') or [] if isinstance(item, dict) and not item.get('library_origin')]),
    }


def _row(row) -> dict:
    seq, identity, saved_at, label, pinned, summary = row
    return {'id': identity, 'sequence': seq, 'savedAt': datetime.fromtimestamp(saved_at, timezone.utc).isoformat(),
            'label': label, 'checkpoint': bool(pinned), 'summary': json.loads(summary)}


def record(project_id: str, document: dict, *, label: str = '', checkpoint: bool = False, now: float | None = None) -> dict | None:
    """Store a version. Returns the stored version, or None when it matches the latest one."""
    store.safe_component(project_id)
    label = str(label or '').strip()[:LABEL_LIMIT]
    if checkpoint and not label:
        raise ValueError('Name the checkpoint')
    body, digest = _encode(document)
    now = time.time() if now is None else now
    summary = json.dumps(summarize(document))
    with database() as db:
        latest = db.execute('SELECT seq, saved_at, pinned, digest FROM versions WHERE project=? ORDER BY seq DESC LIMIT 1',
                            (project_id,)).fetchone()
        if latest and latest[3] == digest and not checkpoint:
            return None
        if latest and latest[3] == digest and checkpoint and not latest[2]:
            db.execute('UPDATE versions SET label=?, pinned=1 WHERE seq=?', (label, latest[0]))
            seq = latest[0]
        elif latest and not checkpoint and not latest[2] and now - latest[1] < coalesce_seconds():
            db.execute('UPDATE versions SET saved_at=?, digest=?, summary=?, body=? WHERE seq=?',
                       (now, digest, summary, body, latest[0]))
            seq = latest[0]
        else:
            cursor = db.execute('INSERT INTO versions(project,id,saved_at,label,pinned,digest,summary,body) VALUES (?,?,?,?,?,?,?,?)',
                                (project_id, uuid4().hex, now, label, 1 if checkpoint else 0, digest, summary, body))
            seq = cursor.lastrowid
        db.execute('''DELETE FROM versions WHERE project=? AND seq < COALESCE(
            (SELECT seq FROM versions WHERE project=? ORDER BY seq DESC LIMIT 1 OFFSET ?), 0)''',
                   (project_id, project_id, version_limit() - 1))
        row = db.execute('SELECT seq,id,saved_at,label,pinned,summary FROM versions WHERE seq=?', (seq,)).fetchone()
    return _row(row) if row else None


def list_versions(project_id: str) -> list[dict]:
    store.safe_component(project_id)
    if not (store.DATA_DIR / 'project-versions.sqlite3').is_file():
        return []
    with database() as db:
        return [_row(row) for row in db.execute(
            'SELECT seq,id,saved_at,label,pinned,summary FROM versions WHERE project=? ORDER BY seq DESC', (project_id,))]


def get_version(project_id: str, version_id: str) -> dict | None:
    store.safe_component(project_id)
    if not (store.DATA_DIR / 'project-versions.sqlite3').is_file():
        return None
    with database() as db:
        row = db.execute('SELECT seq,id,saved_at,label,pinned,summary,body FROM versions WHERE project=? AND id=?',
                         (project_id, str(version_id))).fetchone()
    if not row:
        return None
    return {**_row(row[:6]), 'project': json.loads(zlib.decompress(row[6]).decode('utf-8'))}


def delete_project_versions(project_id: str) -> None:
    if (store.DATA_DIR / 'project-versions.sqlite3').is_file():
        with database() as db:
            db.execute('DELETE FROM versions WHERE project=?', (project_id,))
