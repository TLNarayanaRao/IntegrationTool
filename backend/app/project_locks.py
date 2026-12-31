"""One user at a time per saved project.

A project that is open in a Studio window has a small lock file in the workspace:
``<data folder>/locks/projects/<project id>.lock``. It is a file, so it also works
between several Studio servers that share one data folder. The window refreshes it
while the project is open. A lock whose window is gone (crash, power loss, lost
network) ends by itself after ``STALE_SECONDS`` without a refresh.

The desktop app has a second lock beside project folders and files that live
outside the workspace (``frontend/electron/projectLocks.cjs``).
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import socket
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import store

STALE_SECONDS = 5 * 60
SESSION_HEADER = 'x-mina-studio-session'
_ID = re.compile(r'[A-Za-z0-9-]{8,64}')
_guard = threading.RLock()


class ProjectLocked(Exception):
    """Another window has the project open. ``detail`` is safe to show."""

    def __init__(self, project_id: str, owner: dict, *, own: bool):
        self.project_id, self.owner, self.own = project_id, owner, own
        who = describe(owner)
        super().__init__('This project is open in another Studio window of this browser.' if own else
                         f'This project is already open by {who}. Only one user can have a project open at a time. '
                         'Ask them to close it, or save a copy of it from Saved projects.')

    @property
    def detail(self) -> dict:
        return {'code': 'project_locked', 'projectId': self.project_id, 'message': str(self),
                'openedBy': describe(self.owner), 'openedAt': self.owner.get('openedAt') or '', 'ownWindow': self.own}


@dataclass(frozen=True)
class Window:
    """The Studio window that asks. ``client`` is the browser it belongs to."""
    session: str
    client: str = ''
    user: str = ''
    place: str = ''
    desktop: bool = False


def _digest(value: str) -> str:
    # The lock file is readable for every user of the workspace: it must not give them the window's identity.
    return hashlib.sha256(value.encode('utf-8')).hexdigest() if value else ''


def window(header: str | None, *, name: str = '', address: str = '', desktop: bool = False) -> Window | None:
    session, _, client = str(header or '').partition('.')
    if not _ID.fullmatch(session) or client and not _ID.fullmatch(client):
        return None
    local = address in ('', '::1', 'localhost') or address.startswith('127.')
    place = socket.gethostname() if local else address
    user = ''.join(character for character in name if character.isprintable()).strip()[:60]
    if desktop and local:
        try:
            user = getpass.getuser()
        except (OSError, KeyError, ImportError):
            pass
    return Window(_digest(session), _digest(client), user, place, desktop and local)


def describe(owner: dict) -> str:
    who, place = str(owner.get('user') or ''), str(owner.get('place') or '')
    return (who or 'another user') + (f' on {place}' if place else '')


def _folder() -> Path:
    return store.PROJECTS_DIR.parent / 'locks' / 'projects'


def _path(project_id: str) -> Path:
    # Identifiers that differ only in letter case are the same project.
    return _folder() / f'{store.safe_component(project_id).casefold()}.lock'


def _now() -> float:
    return time.time()


def _text(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec='seconds')


def _read(path: Path) -> dict | None:
    """The owner. None: no lock. ``{}``: a lock that cannot be read, for example half-written by another server."""
    for attempt in range(4):
        try:
            owner = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(owner, dict) and owner.get('session'):
                return owner
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            pass
        time.sleep(0.02 * attempt)
    return {}


def _stale(path: Path, owner: dict) -> bool:
    try:
        beat = datetime.fromisoformat(str(owner.get('heartbeatAt'))).timestamp()
    except ValueError:
        try:
            beat = path.stat().st_mtime
        except OSError:
            return True
    return _now() - beat > STALE_SECONDS


def _write(path: Path, owner: dict) -> None:
    temporary = path.with_name(f'{path.name}.{uuid4().hex}.tmp')
    try:
        temporary.write_text(json.dumps(owner), encoding='utf-8')
        for attempt in range(6):
            try:
                temporary.replace(path)
                return
            except PermissionError:  # Windows: another server is reading the file
                if attempt == 5:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


def _record(item: Window, opened: str | None = None) -> dict:
    now = _text(_now())
    return {'product': 'MINA Studio', 'session': item.session, 'client': item.client, 'user': item.user, 'place': item.place,
            'desktop': item.desktop, 'openedAt': opened or now, 'heartbeatAt': now}


def _same_person(owner: dict, item: Window) -> bool:
    return bool(item.client and owner.get('client') == item.client)


def _same_desktop(owner: dict, item: Window) -> bool:
    """The desktop app has one window. Its own lock from before a crash or restart does not stop it."""
    return bool(item.desktop and owner.get('desktop') and item.user and owner.get('user') == item.user
                and owner.get('place') == item.place)


def holder(project_id: str) -> dict | None:
    """Who has the project open now."""
    path = _path(project_id)
    owner = _read(path)
    return None if owner is None or _stale(path, owner) else owner


def acquire(project_id: str, item: Window, *, take_over: bool = False) -> dict:
    """Lock the project for this window, or raise ProjectLocked."""
    path = _path(project_id)
    with _guard:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = _record(item)
        try:
            with open(path, 'x', encoding='utf-8') as file:
                file.write(json.dumps(record))
            return record
        except FileExistsError:
            pass
        owner = _read(path) or {}
        if owner.get('session') == item.session:
            record['openedAt'] = owner.get('openedAt') or record['openedAt']
        elif not _stale(path, owner):
            own = _same_person(owner, item)
            if not (_same_desktop(owner, item) or own and take_over):
                raise ProjectLocked(project_id, owner, own=own)
        _write(path, record)
        # Two servers can take over an abandoned lock at the same moment: the last writer keeps it, and the
        # other window is told now or at its next refresh. Its saves are refused from then on.
        confirmed = _read(path) or {}
        if confirmed.get('session') != item.session:
            raise ProjectLocked(project_id, confirmed, own=False)
        return record


def refresh(project_ids: list[str], item: Window) -> list[dict]:
    """Keep the locks of the open projects. Returns those another window has now."""
    lost = []
    for project_id in project_ids:
        try:
            acquire(project_id, item)
        except ProjectLocked as error:
            lost.append(error.detail)
    return lost


def release(project_id: str, item: Window | None) -> bool:
    if item is None:
        return False
    path = _path(project_id)
    with _guard:
        if (_read(path) or {}).get('session') != item.session:
            return False
        path.unlink(missing_ok=True)
        return True


def forget(project_id: str) -> None:
    """The project was deleted."""
    try:
        _path(project_id).unlink(missing_ok=True)
    except OSError:
        pass  # it ends by itself


def require_free(project_id: str, item: Window | None) -> None:
    """Refuse a change of a project that another window has open."""
    owner = holder(project_id)
    if owner is not None and (item is None or owner.get('session') != item.session):
        raise ProjectLocked(project_id, owner, own=bool(item and _same_person(owner, item)))


def opened_elsewhere(item: Window | None) -> dict[str, dict]:
    """Projects other windows have open, by lower-case identifier, for the list of saved projects."""
    result = {}
    folder = _folder()
    if not folder.is_dir():
        return result
    for path in folder.glob('*.lock'):
        owner = _read(path)
        if owner is None or _stale(path, owner) or item and owner.get('session') == item.session:
            continue
        own = bool(item and _same_person(owner, item))
        result[path.name[:-len('.lock')]] = {'openedBy': 'another window of this browser' if own else describe(owner),
                                             'openedAt': owner.get('openedAt') or ''}
    return result
