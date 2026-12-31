from .json_exact import dumps_exact
import json, os, re, shutil, sqlite3, threading, time
from unicodedata import normalize
from contextlib import closing
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any
from uuid import uuid4
from .models import Project
from .password_properties import PasswordCipher, transform_passwords
from .retry_policy import outbound_activity

DATA_DIR = Path(os.environ.get('MINA_DATA_DIR', Path(__file__).parents[1] / 'data')).expanduser().resolve()
PROJECTS_DIR = DATA_DIR / 'projects'
LEGACY_DB = DATA_DIR / 'mina.db'
STORE_LOCK = threading.RLock()


class WorkspaceReadError(ValueError):
    """Safe to show in Studio without exposing saved configuration values."""


class InvalidIdentifierError(ValueError):
    """A project, task or resource identifier cannot name a workspace file."""


class ProjectRevisionConflict(ValueError):
    """The saved project changed after the caller loaded the revision it edited."""

    def __init__(self, current: str):
        super().__init__('The project was changed after you opened it. Reload it or save again to replace the newer version.')
        self.current = current


def password_cipher() -> PasswordCipher:
    return PasswordCipher(DATA_DIR)


def synchronized(operation):
    @wraps(operation)
    def locked(*args, **kwargs):
        with STORE_LOCK: return operation(*args, **kwargs)
    return locked

def safe_component(value: str) -> str:
    reserved = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}
    if not value or not re.fullmatch(r'[A-Za-z0-9_.-]+', value) or value in ('.','..') or value.endswith('.') or value.split('.')[0].upper() in reserved:
        raise InvalidIdentifierError('Identifiers may contain only letters, numbers, dot, dash, and underscore')
    return value

def project_dir(project_id: str) -> Path:
    safe = safe_component(project_id)
    root = PROJECTS_DIR.resolve(); target = (PROJECTS_DIR / safe).resolve()
    if target.parent != root: raise InvalidIdentifierError('Invalid project id')
    return target


def _revision_of(folder: Path) -> str:
    """Hash the committed workspace files. Empty when the project is not saved."""
    import hashlib
    descriptor = folder / 'project.json'
    try:
        digest = hashlib.sha256(b'project.json\0' + descriptor.read_bytes())
    except FileNotFoundError:
        return ''
    for category in ('tasks', 'resources'):
        for path in sorted((folder / category).glob('*.json')):
            try:
                content = path.read_bytes()
            except FileNotFoundError:
                continue
            digest.update(f'\0{category}/{path.name}\0'.encode('utf-8'))
            digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest()[:32]


@synchronized
def project_revision(project_id: str) -> str:
    """Opaque revision of the saved project, used for optimistic concurrency."""
    return _revision_of(project_dir(project_id))


@synchronized
def project_exists(project_id: str) -> str | None:
    """Return the saved folder name of a project with this id (case-insensitive), if any."""
    folder = project_dir(project_id)
    if (folder / 'project.json').exists() or _has_workspace_files(folder):
        return folder.name
    return _project_id_conflict(folder, project_id)


@synchronized
def backup_project(project_id: str) -> Path | None:
    """Copy the saved project folder to DATA_DIR/backups/projects before it is replaced."""
    from datetime import datetime, timezone
    name = project_exists(project_id)
    if name is None:
        return None
    source = PROJECTS_DIR / name
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target = PROJECTS_DIR.parent / 'backups' / 'projects' / f'{name}-{stamp}'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target)
    _prune_project_backups(target.parent, name)
    return target


def _backup_limit() -> int:
    try:
        return max(1, int(os.environ.get('MINA_PROJECT_BACKUP_LIMIT', '10')))
    except ValueError:
        return 10


def _prune_project_backups(folder: Path, name: str) -> None:
    """Keep the newest backups of one project so repeated imports cannot fill the disk."""
    pattern = re.compile(re.escape(name) + r'-\d{8}T\d{12}Z')
    backups = sorted((entry for entry in folder.iterdir() if entry.is_dir() and pattern.fullmatch(entry.name)),
                     key=lambda entry: entry.name)
    for stale in backups[:-_backup_limit()]:
        shutil.rmtree(stale, ignore_errors=True)

def _project_id_conflict(folder: Path, project_id: str) -> str | None:
    # Studio tabs are case-insensitive even on case-sensitive filesystems.
    # Check new IDs against siblings, but avoid scanning on normal saves.
    if not folder.exists() and folder.parent.exists():
        return next((entry.name for entry in folder.parent.iterdir()
                     if entry.name.casefold() == project_id.casefold() and entry.is_dir()), None)
    if folder.name != project_id and folder.name.casefold() == project_id.casefold():
        return folder.name
    return None


def write_json(path: Path, value, *, undo=None):
    # Half of an emoji in a design is a mistake of the editor or the clipboard: refuse it here, before anything is saved.
    encoded = dumps_exact(value, ensure_ascii=False, separators=(',', ':'), half_characters=False).encode('utf-8')
    try:
        previous = path.read_bytes()
    except FileNotFoundError:
        previous = None
    if previous == encoded:
        return
    _replace_bytes(path, encoded)
    if undo is not None:
        undo.append((path, previous))


def _while_in_use(operation, attempts=8):
    """Windows refuses to replace or delete a file that another thread or a virus scanner reads right now."""
    for attempt in range(attempts):
        try:
            return operation()
        except PermissionError:
            if os.name != 'nt' or attempt == attempts - 1:
                raise
            time.sleep(0.01 * 2 ** min(attempt, 5))


def _read_summary(descriptor):
    return json.loads(_while_in_use(lambda: descriptor.read_text(encoding='utf-8-sig'), attempts=6))


def _replace_bytes(path, encoded):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f'.{uuid4().hex}.tmp')
    try:
        temporary.write_bytes(encoded)
        _while_in_use(lambda: temporary.replace(path))
    finally:
        temporary.unlink(missing_ok=True)

_WINDOWS_MAX_PATH = 260
# _replace_bytes writes "<file>.<32 hex>.tmp" next to the target first.
_TEMPORARY_SUFFIX = 38


def _path_too_long(error: OSError, targets) -> bool:
    """True when a save failed because a workspace path exceeds the OS limit."""
    import errno
    if getattr(error, 'winerror', None) == 206 or error.errno == errno.ENAMETOOLONG:
        return True
    return os.name == 'nt' and any(len(str(path)) + _TEMPORARY_SUFFIX >= _WINDOWS_MAX_PATH for path in targets)


def supports_outbound_retry(activity) -> bool:
    return outbound_activity(activity.type, str(activity.config.get('operation') or ''))

def clean_activity_policies(project: Project) -> None:
    for task in project.tasks:
        for activity in task.activities:
            if supports_outbound_retry(activity): continue
            advanced = activity.config.get('advanced')
            if not isinstance(advanced, dict): continue
            for key in list(advanced):
                if key.startswith('retry'): advanced.pop(key)

def _object_names(project: Project | None) -> dict:
    if project is None: return {}
    names = {}
    key = lambda value: normalize('NFKC', '-'.join(value.split())).lower()
    for category in ('tasks', 'resources', 'schemas'):
        for item in getattr(project, category):
            scope = key(item.package_path), key(item.name)
            names.setdefault(scope, {})[category, item.id] = item
    return names


@synchronized
def save_project(project: Project, *, enforce_names: bool = False, expected_revision: str | None = None) -> Project:
    """Save a project. With ``expected_revision``, refuse to replace a newer saved revision."""
    if expected_revision is not None:
        current = _revision_of(project_dir(project.id))
        if current != expected_revision:
            raise ProjectRevisionConflict(current)
    if project.libraries or any(item.library_origin for item in (*project.tasks, *project.resources, *project.schemas)):
        from .integration_libraries import validate_project_references
        validate_project_references(project)
    if enforce_names:
        conflicts = {scope: entries for scope, entries in _object_names(project).items() if len(entries) > 1}
        previous = _object_names(get_project(project.id, reveal_passwords=False)) if conflicts else {}
        for scope, entries in conflicts.items():
            if not entries.keys() <= previous.get(scope, {}).keys():
                item = next(iter(entries.values()))
                raise ValueError(f'An object named “{item.name}” already exists in package “{item.package_path}”.')
    # Reject malformed child identifiers before changing any saved files.
    safe_component(project.id)
    for item in [*project.tasks, *project.resources]: safe_component(item.id)
    for items in (project.tasks, project.resources):
        if len({item.id.casefold() for item in items}) != len(items): raise ValueError('Task and resource identifiers must be unique within their collection')
    # Match library and deployment ID checks before committing a workspace.
    if len({schema.id.casefold() for schema in project.schemas}) != len(project.schemas):
        raise ValueError('Schema identifiers must be unique across the project')
    clean_activity_policies(project)
    folder = project_dir(project.id); tasks_dir = folder / 'tasks'; resources_dir = folder / 'resources'
    descriptor = folder / 'project.json'
    if conflict := _project_id_conflict(folder, project.id):
        raise ValueError(f'Project ID {project.id!r} conflicts with existing project {conflict!r}.')
    try:
        previous = json.loads(descriptor.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        previous = {}
    except (ValueError, RecursionError):
        # A damaged descriptor cannot be opened, so the only recovery is to
        # save or import a good copy over it. The folder already has this
        # project's exact id (checked above), so nothing else is replaced.
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    if previous.get('id', project.id) != project.id:
        raise ValueError('Saved project ID does not match the requested project.')
    previous_properties = previous.get('properties', {})
    project = transform_passwords(project, password_cipher(), previous=previous_properties)
    metadata = project.model_dump(exclude={'tasks','resources','process'})
    if project.files and not (own := [item.model_dump() for item in project.files if not item.library_origin]):
        metadata.pop('files', None)
    elif project.files:
        metadata['files'] = own
    if project.libraries:
        metadata['schemas'] = [item.model_dump() for item in project.schemas if not item.library_origin]
        metadata['custom_functions'] = [item.model_dump() for item in project.custom_functions if not item.library_origin]
    # The descriptor commits the save last. Keep only changed files in
    # the undo log so metadata-only edits do not copy the entire workspace.
    undo = []
    try:
        for category, directory in (('tasks', tasks_dir), ('resources', resources_dir)):
            order = []
            active = set()
            for item in getattr(project, category):
                if project.libraries and item.library_origin:
                    continue
                path = directory / f'{safe_component(item.id)}.json'
                write_json(path, item.model_dump(), undo=undo)
                active.add(path)
                order.append(item.id)
            metadata[category + '_order'] = order
            for path in directory.glob('*.json'):
                if path not in active:
                    previous = path.read_bytes()
                    _while_in_use(path.unlink)
                    undo.append((path, previous))
        write_json(descriptor, metadata)
    except Exception as error:
        failures = []
        for path, previous in reversed(undo):
            try:
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    _replace_bytes(path, previous)
            except OSError:
                failures.append(path.name)
        if failures:
            raise OSError('Save failed and could not restore: ' + ', '.join(failures)) from error
        targets = [descriptor, *(tasks_dir / f'{item.id}.json' for item in project.tasks),
                   *(resources_dir / f'{item.id}.json' for item in project.resources)]
        if isinstance(error, OSError) and _path_too_long(error, targets):
            raise ValueError('A project, task or connection identifier is too long for a Windows file path. '
                             'Use a shorter identifier.') from error
        raise
    return project

def _workspace_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        raise WorkspaceReadError(f'Cannot read {path.name}. Check access or restore the saved file.') from None
    if not isinstance(data, dict):
        raise WorkspaceReadError(f'Expected a JSON object in {path.name}.')
    return data


def _workspace_items(directory: Path, order: list[str]) -> list[dict]:
    # Keep external additions in filename order, after the saved items. Never
    # let model defaults replace a missing task with an empty Main Subtask.
    if not isinstance(order, list) or any(not isinstance(key, str) for key in order):
        raise WorkspaceReadError(f'Invalid {directory.name} order in project.json.')
    indexed = {}
    seen = set()
    for path in sorted(directory.glob('*.json')):
        item = _workspace_object(path)
        key = item.get('id', 'main' if directory.name == 'tasks' else None)
        if not isinstance(key, str) or not key:
            raise WorkspaceReadError(f'Missing identifier in {directory.name}/{path.name}.')
        if key.casefold() in seen:
            raise WorkspaceReadError(f'Duplicate identifier in {directory.name}/{path.name}. Check for copied files.')
        seen.add(key.casefold())
        indexed[key] = item
    result = []
    for key in order:
        if key not in indexed:
            raise WorkspaceReadError(f'Missing or repeated {directory.name} ID {key!r}. Check project.json and restore the corresponding file.')
        result.append(indexed.pop(key))
    result.extend(indexed.values())
    return result


def _has_workspace_files(folder: Path) -> bool:
    return any(next((folder / category).glob('*.json'), None) for category in ('tasks', 'resources'))


@synchronized
def get_project(project_id: str, *, reveal_passwords=True) -> Project | None:
    folder = project_dir(project_id); descriptor = folder / 'project.json'
    if not descriptor.exists():
        if _has_workspace_files(folder):
            raise WorkspaceReadError(f'Missing project.json for {project_id}. Restore it before opening the project.')
        migrated = legacy_project(project_id)
        if migrated is None: return None
        saved = save_project(migrated)
        return transform_passwords(saved, password_cipher(), reveal=True) if reveal_passwords else saved
    metadata = _workspace_object(descriptor)
    if metadata.get('id') != project_id:
        return None
    for category in ('tasks', 'resources'):
        metadata[category] = _workspace_items(folder / category, metadata.pop(category + '_order', []))
    try:
        project = Project.model_validate(metadata)
    except ValueError:
        raise WorkspaceReadError(f'Invalid saved configuration for {project_id}. Check the project, task and resource files.') from None
    return transform_passwords(project, password_cipher(), reveal=reveal_passwords)


@synchronized
def list_projects(*, reveal_passwords=True, unavailable: list[str] | None = None) -> list[Project]:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    projects = []
    known = set()
    for folder in sorted(PROJECTS_DIR.iterdir()):
        if not folder.is_dir():
            continue
        # Never restore an older database copy over an unreadable workspace.
        known.add(folder.name.casefold())
        try:
            item = get_project(folder.name, reveal_passwords=reveal_passwords)
        except ValueError:
            if unavailable is None:
                raise
            unavailable.append(folder.name)
            continue
        if item:
            projects.append(item)
    for item in legacy_projects():
        if item.id.casefold() not in known:
            known.add(item.id.casefold())
            saved = save_project(item)
            projects.append(transform_passwords(saved, password_cipher(), reveal=True) if reveal_passwords else saved)
    return sorted(projects, key=lambda item: item.name.lower())

def _last_change(folder: Path) -> str:
    """When a file of the saved project was last written, as UTC text; empty when it cannot be read."""
    latest = 0.0
    for directory in (folder, folder / 'tasks', folder / 'resources'):
        try:
            with os.scandir(directory) as entries:
                latest = max([latest, *(entry.stat().st_mtime for entry in entries if entry.name.endswith('.json'))])
        except OSError:
            continue
    return datetime.fromtimestamp(latest, timezone.utc).isoformat(timespec='seconds') if latest else ''


@synchronized
def copy_project(project_id: str, name: str) -> Project | None:
    """Save the stored project again under a new name and identifier. Encrypted passwords are kept."""
    source = get_project(project_id, reveal_passwords=True)
    if source is None:
        return None
    name = name.strip()
    if not name or len(name) > 120 or not name.isprintable():
        raise ValueError('Enter a name of 1 to 120 characters for the copy.')
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', name).strip('-')[:60].strip('-').lower() or 'project'
    data = source.model_dump()
    data.update(id=f'{slug}-{uuid4()}', name=name)
    # The copy is an application of its own, so it must not build a package with the original's name.
    data['packaging'] = {**(data.get('packaging') or {}), 'artifact_name': ''}
    return save_project(Project.model_validate(data))


def list_project_summaries() -> list[dict[str, Any]]:
    # Without the store lock, so that a long list does not hold up the saves of other users. Each file is
    # replaced as a whole, so it is never read half-written.
    summaries = {}
    # Not glob('*/project.json'): on Windows that skips a file which a save replaces at that moment.
    for descriptor in [folder / 'project.json' for folder in PROJECTS_DIR.glob('*')]:
        try:
            item = _read_summary(descriptor)
            if item.get('id') != descriptor.parent.name or not isinstance(item.get('name'), str):
                continue
            summaries[item['id']] = {'id': item['id'], 'name': item['name'],
                                     'environment': item.get('active_environment') or 'local',
                                     'tasks': len(item.get('tasks_order') or []), 'changedAt': _last_change(descriptor.parent)}
        except (OSError, ValueError, AttributeError):
            continue
    for item in legacy_projects():
        folder = PROJECTS_DIR / item.id
        if item.id not in summaries and not (folder / 'project.json').exists() and not _has_workspace_files(folder):
            summaries[item.id] = {'id': item.id, 'name': item.name, 'environment': item.active_environment,
                                  'tasks': len(item.tasks), 'changedAt': ''}
    return sorted(summaries.values(), key=lambda item: item['name'].casefold())


@synchronized
def delete_project(project_id: str) -> bool:
    folder = project_dir(project_id)
    descriptor = folder / 'project.json'
    if descriptor.is_file():
        try:
            saved = json.loads(descriptor.read_text(encoding='utf-8-sig'))
            saved_id = saved.get('id') if isinstance(saved, dict) else None
        except (ValueError, RecursionError):
            # A corrupt descriptor must not make the project undeletable. Only
            # delete the folder whose name exactly matches the requested id.
            saved_id = project_id if folder.name == project_id else None
        if saved_id != project_id:
            return False
    deleted = folder.exists()
    if deleted: _while_in_use(lambda: shutil.rmtree(folder))
    if LEGACY_DB.exists():
        try:
            with closing(sqlite3.connect(LEGACY_DB)) as conn:
                cursor = conn.execute('DELETE FROM projects WHERE id = ?', (project_id,))
                deleted = deleted or cursor.rowcount > 0
                conn.commit()
        except sqlite3.Error: pass
    return deleted

def _legacy_rows(project_id: str | None = None) -> list[Project]:
    if not LEGACY_DB.exists(): return []
    projects = []
    try:
        with closing(sqlite3.connect(LEGACY_DB)) as conn:
            rows = (conn.execute('SELECT id, body FROM projects') if project_id is None else
                    conn.execute('SELECT id, body FROM projects WHERE id = ?', (project_id,)))
            for identity, body in rows:
                try:
                    if not isinstance(identity, str): continue
                    safe_component(identity)
                    project = Project.model_validate_json(body)
                except (ValueError, TypeError):
                    continue
                if project.id == identity:
                    projects.append(project)
    except sqlite3.Error:
        return []
    return projects


def legacy_projects() -> list[Project]:
    return _legacy_rows()


def legacy_project(project_id: str) -> Project | None:
    return next(iter(_legacy_rows(project_id)), None)
