"""Local version history of saved Studio projects.

Every successful Studio save records the saved project (the same document the
save returned to Studio, so password properties stay encrypted). Studio also saves automatically shortly
after each edit. Automatic saves are combined into one version for
``MINA_PROJECT_VERSION_COALESCE_SECONDS`` from the first of them; the period is
not extended by later edits. A version the user saved, and a named checkpoint,
is never replaced. At most ``MINA_PROJECT_VERSION_LIMIT`` versions are kept per
project; the oldest automatic versions are pruned first.

The files of a project (Resources > Files) are stored once per project and
shared by the versions that contain them; they are removed with the last one.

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
# Values of the "pinned" column.
AUTOMATIC, CHECKPOINT, SAVED = 0, 1, 2
# Which task is open, and the runtime's copy of it: not a change to the project.
VIEW_KEYS = ('active_task_id', 'process', 'updated_at', 'revision')


def _setting(name, default):
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def version_limit() -> int:
    return max(1, _setting('MINA_PROJECT_VERSION_LIMIT', 200))


def coalesce_seconds() -> int:
    return _setting('MINA_PROJECT_VERSION_COALESCE_SECONDS', 30)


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
            if 'started_at' not in {row[1] for row in db.execute('PRAGMA table_info(versions)')}:
                try:
                    db.execute('ALTER TABLE versions ADD COLUMN started_at REAL')
                except sqlite3.OperationalError as error:
                    # Another Studio process sharing the data folder added it first.
                    if 'duplicate column' not in str(error).lower():
                        raise
            db.execute('CREATE INDEX IF NOT EXISTS versions_project_seq ON versions(project, seq DESC)')
            db.execute('''CREATE TABLE IF NOT EXISTS version_files (
                project TEXT NOT NULL, digest TEXT NOT NULL, content BLOB NOT NULL, PRIMARY KEY(project, digest))''')
            db.execute('CREATE TABLE IF NOT EXISTS version_file_uses (seq INTEGER NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(seq, digest))')
            with db:
                yield db
        finally:
            db.close()


def _encode(document) -> tuple[bytes, str]:
    def encode(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str).encode('utf-8', 'backslashreplace')
    content = {key: value for key, value in document.items() if key not in VIEW_KEYS}
    return zlib.compress(encode(document), 6), hashlib.sha256(encode(content)).hexdigest()


def _split_files(document) -> tuple[dict, dict[str, str]]:
    """The document with a digest instead of the content of each file, and the contents by digest."""
    if not document.get('files'):
        return document, {}
    contents, files = {}, []
    for item in document['files']:
        content = str(item.get('content') or '')
        digest = hashlib.sha256(content.encode('utf-8', 'backslashreplace')).hexdigest()
        contents[digest] = content
        files.append({**{key: value for key, value in item.items() if key != 'content'}, 'content_sha256': digest})
    return {**document, 'files': files}, contents


def _store_files(db, project_id, seq, contents) -> None:
    db.execute('DELETE FROM version_file_uses WHERE seq=?', (seq,))
    for digest, content in contents.items():
        if not db.execute('SELECT 1 FROM version_files WHERE project=? AND digest=?', (project_id, digest)).fetchone():
            db.execute('INSERT INTO version_files VALUES (?,?,?)', (project_id, digest, zlib.compress(content.encode('utf-8', 'backslashreplace'), 6)))
        db.execute('INSERT OR IGNORE INTO version_file_uses VALUES (?,?)', (seq, digest))


def _drop_unused_files(db, project_id) -> None:
    if db.execute('SELECT 1 FROM version_files WHERE project=? LIMIT 1', (project_id,)).fetchone():
        db.execute('DELETE FROM version_file_uses WHERE seq NOT IN (SELECT seq FROM versions)')
        db.execute("""DELETE FROM version_files WHERE project=? AND digest NOT IN (SELECT uses.digest FROM version_file_uses uses
            JOIN versions ON versions.seq=uses.seq WHERE versions.project=?)""", (project_id, project_id))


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
            'label': label, 'checkpoint': pinned == CHECKPOINT, 'saved': pinned == SAVED, 'summary': json.loads(summary)}


def record(project_id: str, document: dict, *, label: str = '', checkpoint: bool = False, autosave: bool = False,
           now: float | None = None) -> dict | None:
    """Store a version. Returns the stored version, or None when it matches the latest one."""
    store.safe_component(project_id)
    label = str(label or '').strip()[:LABEL_LIMIT]
    if checkpoint and not label:
        raise ValueError('Name the checkpoint')
    stored, contents = _split_files(document)
    body, digest = _encode(stored)
    now = time.time() if now is None else now
    summary = json.dumps(summarize(document))
    kind = CHECKPOINT if checkpoint else AUTOMATIC if autosave else SAVED
    with database() as db:
        latest = db.execute('SELECT seq, COALESCE(started_at, saved_at), pinned, digest FROM versions WHERE project=? ORDER BY seq DESC LIMIT 1',
                            (project_id,)).fetchone()
        unchanged = bool(latest) and latest[3] == digest
        if unchanged and not checkpoint and (autosave or latest[2] != AUTOMATIC):
            return None
        if unchanged and latest[2] != CHECKPOINT:
            # The content is already stored: naming or saving it makes that version permanent.
            db.execute('UPDATE versions SET label=?, pinned=? WHERE seq=?', (label, kind, latest[0]))
            seq = latest[0]
        elif latest and not checkpoint and latest[2] == AUTOMATIC and now - latest[1] < coalesce_seconds():
            earlier = db.execute('SELECT seq, digest FROM versions WHERE project=? AND seq<? ORDER BY seq DESC LIMIT 1',
                                 (project_id, latest[0])).fetchone()
            if autosave and earlier and earlier[1] == digest:
                # The edit was undone: the project matches the version before it again.
                db.execute('DELETE FROM versions WHERE seq=?', (latest[0],))
                _drop_unused_files(db, project_id)
                return None
            db.execute('UPDATE versions SET saved_at=?, pinned=?, digest=?, summary=?, body=? WHERE seq=?',
                       (now, kind, digest, summary, body, latest[0]))
            seq = latest[0]
        else:
            cursor = db.execute('INSERT INTO versions(project,id,saved_at,started_at,label,pinned,digest,summary,body) VALUES (?,?,?,?,?,?,?,?,?)',
                                (project_id, uuid4().hex, now, now, label, kind, digest, summary, body))
            seq = cursor.lastrowid
        _store_files(db, project_id, seq, contents)
        excess = db.execute('SELECT COUNT(*) FROM versions WHERE project=?', (project_id,)).fetchone()[0] - version_limit()
        if excess > 0:
            db.execute('''DELETE FROM versions WHERE seq IN (SELECT seq FROM versions WHERE project=? AND seq<>?
                ORDER BY pinned<>0, seq LIMIT ?)''', (project_id, seq, excess))
        _drop_unused_files(db, project_id)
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
        document = json.loads(zlib.decompress(row[6]).decode('utf-8'))
        for item in document.get('files') or []:
            if digest := item.pop('content_sha256', None):
                kept = db.execute('SELECT content FROM version_files WHERE project=? AND digest=?', (project_id, digest)).fetchone()
                item['content'] = zlib.decompress(kept[0]).decode('utf-8') if kept else ''
    return {**_row(row[:6]), 'project': document}


def delete_project_versions(project_id: str) -> None:
    if (store.DATA_DIR / 'project-versions.sqlite3').is_file():
        with database() as db:
            db.execute('DELETE FROM versions WHERE project=?', (project_id,))
            _drop_unused_files(db, project_id)
