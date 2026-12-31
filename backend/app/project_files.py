"""Files of any type kept in a project (Resources > Files and the user's own folders beside it).

A setting such as ``project:/Files/Templates/invoice.xsl`` names one of them. An activity or a
connection gets the path of a private read-only copy on this computer, so the same setting works
in Run, Debug, a deployed package and the exported Python engine.
"""
import atexit
import base64
import functools
import hashlib
import os
import re
import shutil
import stat
import tempfile
import threading
from pathlib import Path

PREFIX = 'project:/'
MAX_PROJECT_FILE_BYTES = 10 * 1024 * 1024
MAX_PROJECT_FILES = 1000
# Folders of Resources that hold something else.
RESERVED_FOLDERS = {'connections', 'libraries', 'lookuptables', 'lookup-tables', 'sharedvariables', 'shared-variables',
                    'taskvariables', 'task-variables', 'code'}
_DEVICE = re.compile(r'(?:CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])', re.I)
_WRITES = {'write', 'delete', 'rename', 'mkdir'}

_lock = threading.Lock()
_root = None
_copies: dict[str, tuple[int, int]] = {}


def folder_problem(folder: str, *, library=False) -> str:
    parts = folder.split('/') if isinstance(folder, str) else ['']
    if not 1 <= len(parts) <= 17 or len(folder) > 1024 or any(
            not re.fullmatch(r'[\w-]{1,64}', part) or _DEVICE.fullmatch(part) for part in parts):
        return f'Invalid folder for a project file: {folder!r}'
    if parts[0].casefold() in RESERVED_FOLDERS and not (library and parts[0] == 'Libraries'):
        return f'{parts[0]} is not a folder for files. Use Files or another folder name.'
    return ''


def name_problem(name: str) -> str:
    if (not isinstance(name, str) or not name or len(name.encode('utf-8', 'surrogatepass')) > 240 or name in ('.', '..')
            or name != name.strip() or name.endswith('.') or re.search(r'[\\/:*?"<>|\x00-\x1f\x7f\ud800-\udfff]', name)
            or _DEVICE.fullmatch(name.split('.')[0].strip())):
        return f'Invalid project file name: {name!r}'
    return ''


def check_files(files, folders, *, library=False) -> None:
    """Raise ValueError for a set of files that cannot be stored on every computer.

    ``library``: the files of a library, which can include those of the libraries it uses (Libraries/<alias>/...)."""
    for folder in [*folders, *(item.folder for item in files)]:
        if problem := folder_problem(folder, library=library):
            raise ValueError(problem)
    if len(files) > MAX_PROJECT_FILES:
        raise ValueError(f'A project can hold at most {MAX_PROJECT_FILES:,} files')
    directories = set()
    for folder in [*folders, *(item.folder for item in files)]:
        parts = folder.casefold().split('/')
        directories.update('/'.join(parts[:index]) for index in range(1, len(parts) + 1))
    seen, total = set(), 0
    for item in files:
        if problem := name_problem(item.name):
            raise ValueError(problem)
        key = f'{item.folder}/{item.name}'.casefold()
        if key in seen or key in directories:
            raise ValueError(f'{item.folder} already contains {item.name}')
        seen.add(key)
        text = item.content
        if len(text) % 4 or not re.fullmatch(r'[A-Za-z0-9+/]*={0,2}', text):
            raise ValueError(f'The content of {item.folder}/{item.name} is not valid Base64')
        total += len(text) // 4 * 3 - text.count('=')
    if total > MAX_PROJECT_FILE_BYTES:
        raise ValueError(f'The files of a project can be at most {MAX_PROJECT_FILE_BYTES // 1048576} MB together')


def find_file(project, reference: str):
    """The file a ``project:/...`` setting names. An exact match wins over one that differs in case."""
    wanted = reference[len(PREFIX):].strip('/')
    files = getattr(project, 'files', None) or []
    for item in files:
        if f'{item.folder}/{item.name}' == wanted:
            return item
    return next((item for item in files if f'{item.folder}/{item.name}'.casefold() == wanted.casefold()), None)


def _holds_private_key(item) -> bool:
    return (Path(item.name).suffix.lower() in ('.p12', '.pfx', '.jks', '.keystore', '.key', '.ppk')
            or b'PRIVATE KEY-----' in base64.b64decode(item.content))


def files_named_in(files, texts) -> list:
    """The files that the texts of a library name, for publishing them with it."""
    paths = {f'{item.folder}/{item.name}'.casefold(): item for item in files}
    named = {}
    for text in texts:
        for match in re.finditer(re.escape(PREFIX), text):
            rest = text[match.end():].casefold()
            found = [path for path in paths if rest.startswith(path)]
            if found:
                named[max(found, key=len)] = True
                continue
            fixed = re.match(r'[^"\'`,;)}\]\r\n$]*', rest)[0]
            if '${' in rest or fixed.endswith('/'):  # The rest of the path is only known at run time.
                named.update((path, True) for path in paths if path.startswith(fixed))
            elif match.start() == 0:
                raise ValueError(f'The project has no file {text[len(PREFIX):]}. Correct the setting that names it before publishing.')
    result = [paths[path] for path in sorted(named)]
    for item in result:
        if _holds_private_key(item):
            raise ValueError(f'{item.folder}/{item.name} holds a private key and cannot be published in a library. '
                             'Set its path through a project property, so each project uses its own key.')
    return result


def _remove_copies(path, owner):
    if os.getpid() != owner:
        return  # A forked worker must not delete the files of its parent.
    def writable(action, target, _error):
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            action(target)
        except OSError:
            pass
    shutil.rmtree(path, onerror=writable)


def _remove_abandoned() -> None:
    """Copies of a process that was killed (kill -9, power loss) and could not clean up. The name holds its process id.

    Linux only: Windows has no harmless way to ask whether a process id is in use.
    """
    if os.name != 'posix':
        return
    try:
        folders = list(Path(tempfile.gettempdir()).glob('mina-files-*-*'))
    except OSError:
        return
    for path in folders:
        try:
            pid, details = int(path.name.split('-')[2]), path.lstat()
            if pid <= 0 or details.st_uid != os.getuid() or not stat.S_ISDIR(details.st_mode):
                continue
            os.kill(pid, 0)  # Signal 0 only checks that the process exists.
        except ProcessLookupError:
            _remove_copies(path, os.getpid())
        except (OSError, ValueError, OverflowError):
            continue


def _folder() -> Path:
    global _root
    if _root is None or not _root.is_dir():
        # A private folder per process. Temporary folders are also cleaned by the system, so it can disappear.
        _remove_abandoned()
        _root = Path(tempfile.mkdtemp(prefix=f'mina-files-{os.getpid()}-'))
        _copies.clear()
        atexit.register(_remove_copies, _root, os.getpid())
    return _root


@functools.lru_cache(maxsize=32)
def _digest(content: str) -> str:
    return hashlib.sha256(content.encode('ascii')).hexdigest()[:24]


def local_path(item) -> str:
    """Path of a read-only copy of the file, written again when it was changed or removed."""
    digest = _digest(item.content)
    with _lock:
        target = _folder() / digest / item.name
        key = str(target)
        try:
            info = target.stat()
            if _copies.get(key) == (info.st_size, info.st_mtime_ns):
                return key
        except OSError:
            pass
        target.parent.mkdir(exist_ok=True)
        handle, partial = tempfile.mkstemp(dir=target.parent)
        with os.fdopen(handle, 'wb') as stream:
            stream.write(base64.b64decode(item.content))
        if target.exists():
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        os.replace(partial, target)
        os.chmod(target, stat.S_IREAD)
        info = target.stat()
        _copies[key] = (info.st_size, info.st_mtime_ns)
        return key


def resolve_file(reference: str, project) -> str:
    item = find_file(project, reference)
    if item is None:
        raise ValueError(f'The project has no file {reference[len(PREFIX):]}. Check Resources > Files in Project Explorer.')
    return local_path(item)


def refuse_changes(config: dict) -> None:
    """Project files are part of the application; an activity may read them, not change them."""
    operation = config.get('operation')
    keys = ('destinationPath', 'targetPath', 'destination', 'toPath', 'newPath') if operation == 'copy' else tuple(config)
    if operation not in _WRITES and operation != 'copy':
        return
    for key in keys:
        if isinstance(config.get(key), str) and config[key].startswith(PREFIX):
            raise ValueError(f'{config[key]} is a file of the project and is read-only here. Write to a folder of this computer instead.')
