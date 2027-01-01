"""Shared local file operations for Studio and both Python archives."""
from .json_exact import dumps_exact
from .text_safety import unencodable
import base64, codecs, errno, gzip, hashlib, io, json, os, shutil, stat, tempfile, uuid, zlib
import fnmatch
import hmac
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
import threading
from contextlib import nullcontext

_APPEND_LOCKS = tuple(threading.Lock() for _ in range(64))


class FileWaitTimeoutError(TimeoutError):
    """The awaited file change did not happen in time."""


class FileChecksumMismatchError(ValueError):
    """The file's digest differed from the expected digest."""


def _boolean(value, default=False):
    if value is None: return default
    if isinstance(value, str): return value.strip().lower() in {'true','1','yes','on'}
    return bool(value)


def byte_limit(value):
    if value in (None,''): return 0
    try:
        number=int(value)
        if str(number)!=str(value).strip() and number!=value: raise ValueError()
        if number<0: raise ValueError()
        return number
    except (ValueError,TypeError,OverflowError) as error:
        raise ValueError('Byte limit must be a nonnegative integer') from error


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():raise InterruptedError('File/transfer operation cancelled')


def compare_file_content(path, comparison, cancel):
    def identity(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    for source in (path, comparison):
        if not stat.S_ISREG(source.stat().st_mode):
            raise ValueError('Compare File Content requires regular files')
    with path.open('rb') as left, comparison.open('rb') as right:
        before = [os.fstat(stream.fileno()) for stream in (left, right)]
        if not all(stat.S_ISREG(info.st_mode) for info in before):
            raise ValueError('Compare File Content requires regular files')
        offset, difference = 0, None
        while True:
            check_cancel(cancel)
            a, b = left.read(65536), right.read(65536)
            if a != b:
                index = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
                difference = offset + index
                break
            if not a:
                break
            offset += len(a)
        for source, stream, info in zip((path, comparison), (left, right), before):
            if identity(info) != identity(os.fstat(stream.fileno())) or identity(info) != identity(source.stat()):
                raise ValueError('A file changed while comparing its contents')
    result = {'path': str(path), 'comparisonPath': str(comparison), 'identical': difference is None,
              'sourceBytes': before[0].st_size, 'comparisonBytes': before[1].st_size}
    if difference is not None:
        result['firstDifferenceOffset'] = difference
    return result


async def run_io(function,*args):
    """Propagate coroutine cancellation to off-thread I/O checkpoints."""
    import asyncio,threading
    cancel=threading.Event()
    task=asyncio.create_task(asyncio.to_thread(function,*args,cancel=cancel))
    try:
        # Waiting for the task does not cancel its worker. After cancellation
        # the callback below owns its result, including the expected interrupt.
        await asyncio.wait((task,))
        return task.result()
    except asyncio.CancelledError:
        cancel.set()
        def finished(result):
            if not result.cancelled():result.exception()
        task.add_done_callback(finished)
        raise


@contextmanager
def staged_file(destination, overwrite=False, cancel=None):
    """Publish a completed file without exposing partial content or clobber races."""
    destination=Path(destination)
    if not destination.parent.is_dir():
        # Name the missing folder, not the internal staging file mkstemp would report.
        raise FileNotFoundError(errno.ENOENT,'Destination directory does not exist',str(destination.parent))
    fd,name=tempfile.mkstemp(prefix='.mina-',suffix='.tmp',dir=destination.parent)
    os.close(fd);temporary=Path(name)
    try:
        yield temporary
        check_cancel(cancel)
        if overwrite: os.replace(temporary,destination)
        elif os.name == 'nt': os.rename(temporary,destination)
        else: os.link(temporary,destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except PermissionError:
            if os.name != 'nt':
                raise
            # Windows refuses to remove a read-only staged copy. A successful
            # Windows publication moves the stage, so this only touches an unpublished file.
            temporary.chmod(stat.S_IREAD | stat.S_IWRITE)
            temporary.unlink(missing_ok=True)


def _number(value, default, label):
    try:
        number = float(default if value in (None, '') else value)
        if number >= 0 and number != float('inf'): return number
    except (TypeError, ValueError): pass
    raise ValueError(f'{label} must be a number of seconds, zero or greater')


def _move(source, destination, overwrite, cancel=None):
    """Move one file, also between drives or mounted volumes."""
    try:
        if overwrite: os.replace(source, destination)
        elif os.name == 'nt': os.rename(source, destination)
        else: os.link(source, destination); source.unlink()
        return
    except OSError as error:
        # Windows reports ERROR_NOT_SAME_DEVICE (17). Some shares refuse hard links.
        other_device = error.errno == errno.EXDEV or getattr(error, 'winerror', None) == 17
        no_links = os.name != 'nt' and not overwrite and error.errno in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS, errno.EMLINK)
        if not (other_device or no_links): raise
    # The source is removed only after the complete copy has been published.
    if no_links and not other_device:
        if destination.exists(): raise FileExistsError(f'{destination} already exists')
        os.rename(source, destination)
        return
    if source.is_symlink():
        if overwrite: destination.unlink(missing_ok=True)
        os.symlink(os.readlink(source), destination)
    else:
        with staged_file(destination, overwrite, cancel) as stage:
            _copy_file(source, stage, cancel)
            shutil.copystat(source, stage)
    source.unlink()


def _move_tree(source, destination, overwrite, cancel=None):
    try:
        return _publish_tree(source, destination, overwrite, cancel)
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, 'winerror', None) != 17: raise
    with tempfile.TemporaryDirectory(prefix='.mina-copy-', dir=destination.parent) as workspace:
        stage = Path(workspace) / 'tree'
        def copy_entry(item, target):
            _copy_file(item, target, cancel)
            shutil.copystat(item, target)
            return target
        shutil.copytree(source, stage, symlinks=True, copy_function=copy_entry)
        extra = _publish_tree(stage, destination, overwrite, cancel)
    try: shutil.rmtree(source)
    except OSError as error:
        extra = {**extra, 'cleanupWarning': f'The folder was copied, but the original could not be removed completely: {error}'}
    return extra


def _publish_tree(source,destination,overwrite,cancel=None):
    check_cancel(cancel)
    backup=None
    if destination.exists():
        if not overwrite: raise FileExistsError(str(destination))
        if not destination.is_dir() or destination.is_symlink(): raise ValueError('Directory destination must be a directory, not a file or link')
        backup=destination.with_name('.mina-backup-'+uuid.uuid4().hex)
        os.replace(destination,backup)
    try:
        check_cancel(cancel)
        os.replace(source,destination)
    except BaseException:
        if backup is not None and not destination.exists(): os.replace(backup,destination)
        raise
    if backup is not None:
        try: shutil.rmtree(backup)
        except OSError as error: return {'backupPath':str(backup),'cleanupWarning':str(error)}
    return {}


def _read_bytes(stream,limit,cancel=None):
    with io.BytesIO() as result:
        while True:
            check_cancel(cancel)
            data=stream.read(min(65536,limit-result.tell()+1) if limit else 65536)
            if not data:return result.getvalue()
            if limit and result.tell()+len(data)>limit:raise ValueError('File content exceeds maximum read bytes')
            result.write(data)


def _copy_file(source,target,cancel=None):
    with open(source,'rb') as incoming,open(target,'wb') as outgoing:
        while True:
            check_cancel(cancel)
            chunk=incoming.read(65536)
            if not chunk:break
            outgoing.write(chunk)
        outgoing.flush();os.fsync(outgoing.fileno())


def _scan_matches(path,pattern,recursive,cancel):
    # Stream common filename patterns; preserve Path.glob semantics for path patterns.
    if any(token in pattern for token in ('/','\\','**')):
        yield from path.rglob(pattern) if recursive else path.glob(pattern)
        return
    if not path.exists():return
    with os.scandir(path) as entries:
        for entry in entries:
            check_cancel(cancel)
            if fnmatch.fnmatch(entry.name,pattern):yield Path(entry.path)
            if recursive and entry.is_dir(follow_symlinks=False):
                try:reparse=getattr(entry.stat(follow_symlinks=False),'st_file_attributes',0)&0x400
                except FileNotFoundError:continue
                if not reparse:yield from _scan_matches(Path(entry.path),pattern,True,cancel)

def _file_info(item: Path, configured: Path, details=None, *, include_timestamp=True) -> dict[str, Any]:
    details = item.stat() if details is None else details
    real = item.resolve()
    # Resolving a path is slow on Windows; only a link lies in another folder than its target.
    linked = item.name in ('', '..') or item.is_symlink() or getattr(os.path, 'isjunction', lambda _path: False)(item)
    return {'fullName': str(real), 'fileName': item.name,
            'location': str(item.parent.resolve() if linked else real.parent), 'configuredFileName': str(configured),
            'type': 'directory' if stat.S_ISDIR(details.st_mode) else 'file',
            'readProtected': not os.access(item, os.R_OK), 'writeProtected': not os.access(item, os.W_OK),
            'size': details.st_size,
            **({'lastModified': datetime.fromtimestamp(details.st_mtime, timezone.utc).isoformat()} if include_timestamp else {})}


def _settling(record, quiet_seconds):
    """Whether a file changed too recently to be complete."""
    if not quiet_seconds or not record.get('lastModified'): return False
    age = datetime.now(timezone.utc).timestamp() - datetime.fromisoformat(record['lastModified']).timestamp()
    return -quiet_seconds < age < quiet_seconds  # a time far in the future is a clock difference


def file_poll_events(output: dict, config: dict, previous: dict[str, tuple] | None) -> tuple[dict, dict[str, tuple]]:
    """Compare two successful polls without emitting events for unchanged paths."""
    quiet_seconds = _number(config.get('stableSeconds'), 0, 'Wait until unchanged')
    event_type = config.get('eventType') or 'Created'
    mode = str(event_type).lower()
    include_existing = _boolean(config.get('includeExisting'))
    current = {}
    created = []
    modified = []
    for record in output.get('files', []):
        if not record.get('fullName'):
            continue
        name = str(record['fullName'])
        signature = (record.get('lastModified'), record.get('size'))
        if _settling(record, quiet_seconds):
            # Still being written. Keep what was known, so that a later poll
            # reports the file once it has stopped changing.
            if previous is None:
                if not include_existing: current[name] = (None, None) if mode in {'modified', 'any', 'all'} else signature
            elif name in previous:
                current[name] = previous[name]
            continue
        current[name] = signature
        if previous is None:
            if include_existing:
                created.append({**record, 'eventType': 'Created'})
        elif name not in previous:
            if mode not in {'modified', 'deleted'}:
                created.append({**record, 'eventType': 'Created'})
        elif mode not in {'created', 'deleted'} and previous[name] != signature:
            modified.append({**record, 'eventType': 'Modified'})
    changed = created + modified
    if previous is not None and mode not in {'created', 'modified'}:
        changed.extend(
            {'fullName': name, 'fileName': Path(name).name, 'eventType': 'Deleted'}
            for name in previous if name not in current
        )
    if _boolean(config.get('omitTimestamp')):
        for record in changed:
            record.pop('lastModified', None)
    return {**output, 'files': changed, 'count': len(changed), 'eventType': event_type}, current


def file_poll_redeliver(event: dict, config: dict, seen: dict[str, tuple] | None) -> dict[str, tuple] | None:
    """Forget the file events of a failed job so the next poll emits them again.

    A poller remembers every file it reported. Without this, a file whose job
    failed (for example before it was archived) was never reported again while
    the listener ran: the failure silently dropped it. Set
    ``redeliverFailedFiles`` to false to keep the report-once behaviour.
    """
    if seen is None or not _boolean(config.get('redeliverFailedFiles', True)):
        return seen
    retained = dict(seen)
    for record in (event or {}).get('files', []) if isinstance(event, dict) else []:
        name = record.get('fullName') if isinstance(record, dict) else None
        if not name:
            continue
        if record.get('eventType') == 'Created':
            retained.pop(str(name), None)  # reported as Created again
        else:
            retained[str(name)] = (None, None)  # differs from any real signature
    return retained


def file_poll_finish(event: dict, config: dict, succeeded: bool) -> list[str]:
    """Delete or move the files of a finished job. Returns problems to log.

    ``postAction`` runs after success. ``failedMoveTo`` moves the files of a
    failed job aside; without it they stay in place and are reported again.
    """
    action = str(config.get('postAction') or 'None').strip().lower() if succeeded else 'move'
    target = str(config.get('moveTo' if succeeded else 'failedMoveTo') or '').strip()
    if action not in {'delete', 'move'} or not succeeded and not target:
        return []
    if action == 'move' and not target:
        return ['The File Poller has no folder to move processed files to']
    problems = []
    for record in (event or {}).get('files', []) if isinstance(event, dict) else []:
        name = record.get('fullName') if isinstance(record, dict) else None
        if not name or record.get('eventType') == 'Deleted': continue
        source = Path(name)
        try:
            if not source.is_file(): continue  # a folder, or already handled by the flow
            if action == 'delete':
                source.unlink()
                continue
            folder = Path(target).expanduser()
            folder.mkdir(parents=True, exist_ok=True)
            destination = folder / source.name
            for attempt in range(100):
                try:
                    _move(source, destination, False)
                    break
                except FileExistsError:
                    # Keep both files when the same name arrives again.
                    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
                    destination = folder / f"{source.stem}-{stamp}{f'-{attempt}' if attempt else ''}{source.suffix}"
            else:
                raise FileExistsError(str(destination))
        except OSError as error:
            problems.append(f'{name} was processed but could not be {"deleted" if action == "delete" else "moved"}: {error}')
    return problems


def _wildcard(path):
    """The files a wildcard path selects, or None for an ordinary path."""
    if not any(token in path.name for token in '*?['): return None
    # A file really named report[1].csv is that file, not a pattern for report1.csv.
    if os.path.lexists(path): return None
    if not path.parent.is_dir(): return []
    return sorted((item for item in path.parent.iterdir() if fnmatch.fnmatch(item.name, path.name)), key=lambda item: item.name.lower())


def _each_match(operation, cfg, path, matches, cancel):
    """Delete, copy or move every file that a wildcard selects."""
    if not matches and not (operation == 'delete' and _boolean(cfg.get('ignoreMissing'))):
        raise FileNotFoundError(errno.ENOENT, 'No file matches', str(path))
    matches = [item for item in matches if not item.is_dir() or item.is_symlink()]
    options = {**cfg}
    if operation != 'delete':
        folder = Path(str(cfg.get('destination') or '').strip() or '.').expanduser()
        if not str(cfg.get('destination') or '').strip(): raise ValueError('Destination path is required')
        if not folder.is_dir():
            if not _boolean(cfg.get('createDirectories')) or folder.exists():
                raise NotADirectoryError(errno.ENOTDIR, 'Several files need an existing destination directory', str(folder))
            folder.mkdir(parents=True, exist_ok=True)
        if not _boolean(cfg.get('overwrite')):
            # Check first, so that a name conflict does not stop the work half way.
            for item in matches:
                if (folder / item.name).exists(): raise FileExistsError(f'{folder / item.name} already exists')
    files = []
    for item in matches:
        result = file_activity(operation, {**options, 'path': str(item)}, None, cancel=cancel)
        files.append(result['fileInfo'] if operation != 'delete' else {'fullName': str(item), 'fileName': item.name})
    return {'path': str(path), 'success': True, 'files': files, 'count': len(files),
            **({'deleted': bool(files)} if operation == 'delete' else {'source': str(path), 'destination': str(folder), 'operation': operation})}


def _wait_for_file(path, cfg, include_timestamp, cancel):
    """Wait until a file is there and complete, has changed, or is gone."""
    import time
    wanted = str(cfg.get('waitFor') or 'Exists').strip().lower()
    if wanted not in {'exists', 'changed', 'deleted'}: raise ValueError('Wait for must be Exists, Changed, or Deleted')
    timeout = _number(cfg.get('timeoutSeconds'), 60, 'Timeout')
    interval = max(.1, _number(cfg.get('pollInterval'), 1, 'Poll interval'))
    quiet = _number(cfg.get('stableSeconds'), 0, 'Wait until unchanged')

    def look():
        matches = _wildcard(path)
        found = path if matches is None else next((item for item in matches if item.is_file()), None)
        try: details = found.stat() if found is not None else None
        except (FileNotFoundError, NotADirectoryError): details = None
        return (found, (details.st_mtime_ns, details.st_size)) if details is not None else (None, None)

    started = time.monotonic()
    _, first = look()
    last, since = first, started
    while True:
        check_cancel(cancel)
        found, state = look()
        now = time.monotonic()
        if state != last: last, since = state, now
        done = state is None if wanted == 'deleted' else state is not None and (wanted == 'exists' or state != first)
        if done and (wanted == 'deleted' or now - since >= quiet):
            return {'path': str(found or path), 'completed': True, 'exists': state is not None, 'waitedSeconds': round(now - started, 3),
                    'fileInfo': _file_info(found, path, include_timestamp=include_timestamp) if found is not None else None}
        remaining = timeout - (now - started)
        if remaining <= 0:
            if _boolean(cfg.get('failOnTimeout'), True):
                raise FileWaitTimeoutError(f'{path}: not {"found complete" if wanted == "exists" else wanted} within {timeout:g} seconds')
            return {'path': str(path), 'completed': False, 'exists': state is not None, 'waitedSeconds': round(now - started, 3),
                    'fileInfo': _file_info(found, path, include_timestamp=include_timestamp) if found is not None else None}
        pause = min(interval, remaining)
        if cancel is not None: cancel.wait(pause)
        else: time.sleep(pause)


def _moment(value, label):
    if value in (None, ''): return None
    try: moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).strip())
    except ValueError: raise ValueError(f'{label} must be an ISO date and time, such as 2026-01-31T08:00:00Z') from None
    return moment.timestamp()  # without an offset: the time of this computer


def file_activity(operation: str, cfg: dict, payload: Any, *, cancel=None) -> dict:
    check_cancel(cancel)
    raw_path = str(cfg.get('path') or cfg.get('filePath') or '').strip()
    if not raw_path: raise ValueError('File path is required')
    if operation == 'path_parts':
        style = cfg.get('pathStyle') or 'Auto'
        windows = PureWindowsPath(raw_path)
        if style == 'Auto':
            style = 'Windows' if windows.drive or '\\' in raw_path else 'POSIX'
        if style not in ('Windows', 'POSIX'):
            raise ValueError('File path style must be Auto, Windows, or POSIX')
        parsed = windows if style == 'Windows' else PurePosixPath(raw_path)
        return {'path': raw_path, 'parent': str(parsed.parent), 'name': parsed.name, 'stem': parsed.stem,
                'extension': parsed.suffix.removeprefix('.'), 'drive': parsed.drive,
                'absolute': parsed.is_absolute(), 'pathStyle': style}
    if operation not in {'read','write','list','poll','delete','rename','copy','checksum','mkdir','exists','compare_content','wait'}: raise ValueError('Unsupported File operation '+str(operation))
    path = Path(raw_path).expanduser()
    if operation == 'compare_content':
        comparison = cfg.get('comparisonPath')
        if not comparison:
            raise ValueError('Comparison file path is required')
        return compare_file_content(path, Path(str(comparison).strip()).expanduser(), cancel)
    include_timestamp = not _boolean(cfg.get('omitTimestamp'))
    if operation == 'wait':
        return _wait_for_file(path, cfg, include_timestamp, cancel)
    if operation in {'delete', 'copy', 'rename'}:
        matches = _wildcard(path)
        if matches is not None:
            return _each_match(operation, cfg, path, matches, cancel)
    if operation == 'exists':
        try:
            details = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            return {'path': str(path), 'exists': False, 'fileInfo': None}
        return {'path': str(path), 'exists': True, 'fileInfo': _file_info(path, path, details, include_timestamp=include_timestamp)}
    if operation == 'mkdir':
        try:
            path.mkdir(parents=_boolean(cfg.get('createDirectories')))
            created = True
        except FileExistsError:
            if not _boolean(cfg.get('allowExisting')) or not path.is_dir():
                raise
            created = False
        return {'path': str(path), 'created': created, 'success': True, 'fileInfo': _file_info(path, path, include_timestamp=include_timestamp)}
    if operation == 'checksum':
        algorithm = str(cfg.get('checksumAlgorithm') or 'SHA-256').strip().lower().replace('-', '')
        if algorithm not in {'sha256', 'sha384', 'sha512'}:
            raise ValueError('Checksum algorithm must be SHA-256, SHA-384, or SHA-512')
        algorithm_label = 'SHA-' + algorithm[3:]
        digest = hashlib.new(algorithm)
        expected = cfg.get('expectedChecksum')
        if expected is not None and not isinstance(expected, str):
            raise ValueError('Expected checksum must be hexadecimal text')
        expected = (expected or '').strip().lower()
        fail_on_mismatch = _boolean(cfg.get('failOnChecksumMismatch'))
        if not expected and fail_on_mismatch:
            raise ValueError('Expected checksum is required when Fail on checksum mismatch is enabled')
        if expected:
            length = digest.digest_size * 2
            if len(expected) != length or any(char not in '0123456789abcdef' for char in expected):
                raise ValueError(f'Expected {algorithm_label} checksum must contain exactly {length} hexadecimal characters')
        limit = byte_limit(cfg.get('maxReadBytes'))
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError('Checksum requires a regular file')
        size = 0
        with path.open('rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError('Checksum requires a regular file')
            if limit and before.st_size > limit:
                raise ValueError('File content exceeds maximum read bytes')
            while True:
                check_cancel(cancel)
                chunk = stream.read(min(65536, limit - size + 1) if limit else 65536)
                if not chunk:
                    break
                size += len(chunk)
                if limit and size > limit:
                    raise ValueError('File content exceeds maximum read bytes')
                digest.update(chunk)
            after = os.fstat(stream.fileno())
            if size != after.st_size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('File changed while calculating its checksum')
        checksum = digest.hexdigest()
        result = {'path': str(path), 'algorithm': algorithm_label, 'checksum': checksum, 'bytesRead': size}
        if expected:
            matched = hmac.compare_digest(checksum, expected)
            if not matched and fail_on_mismatch:
                raise FileChecksumMismatchError(f'File checksum does not match the expected {algorithm_label} digest')
            result['checksumMatched'] = matched
        return result
    if operation == 'write':
        append,overwrite=_boolean(cfg.get('append')),_boolean(cfg.get('overwrite'))
        if path.exists() and not _boolean(cfg.get('overwrite')) and not _boolean(cfg.get('append')):
            raise FileExistsError(f'{path} already exists')
        # Empty Base64 is a valid zero-byte file, not a request to copy the previous activity.
        mapped_binary = 'binaryContent' in (cfg.get('inputMappings') or {})
        binary = (str(cfg.get('writeAs') or 'Text').lower() == 'binary'
                  or cfg.get('binaryContent') not in (None, '')
                  or (mapped_binary and cfg.get('binaryContent') == '' and 'textContent' not in cfg))
        if binary:
            content = cfg.get('binaryContent')
            if content is None:
                content = cfg.get('content', payload if isinstance(payload, (bytes, bytearray, memoryview)) else None)
            if content is None:
                raw = b''
            elif isinstance(content, str):
                raw = base64.b64decode(content, validate=True)
            elif isinstance(content, (bytes, bytearray, memoryview)):
                raw = bytes(content)
            else:
                raise ValueError('Binary file content must be bytes or base64 text')
        else:
            content = cfg.get('textContent', cfg.get('content', payload))
            if content is None and 'textContent' in cfg: content = ''  # a mapped value that is missing, not the word null
            text = content if isinstance(content, str) else dumps_exact(content, indent=2, default=str)
            if _boolean(cfg.get('addLineSeparator')): text += os.linesep
            endings = str(cfg.get('lineEndings') or 'Platform').strip().lower()
            if endings not in {'platform', 'lf', 'crlf', 'as mapped'}: raise ValueError('Line endings must be Platform, LF, CRLF, or As mapped')
            ending = {'lf': '\n', 'crlf': '\r\n'}.get(endings, os.linesep)
            if endings in {'lf', 'crlf'} or endings == 'platform' and ending != '\n':
                text = text.replace('\r\n', '\n').replace('\n', ending)
            raw = None
        check_cancel(cancel)
        if _boolean(cfg.get('createDirectories'), True): path.parent.mkdir(parents=True, exist_ok=True)
        # Windows appends are "seek to the end, then write": two jobs doing that at
        # the same moment overwrite each other's lines.
        with _APPEND_LOCKS[hash(os.path.normcase(os.path.abspath(path))) % len(_APPEND_LOCKS)] if append else nullcontext():
            if raw is None:
                raw = encode_text(text, cfg.get('encoding'), continued=append and path.exists() and path.stat().st_size > 0)
            if str(cfg.get('compression') or 'None').lower()=='gzip':raw=gzip.compress(raw)
            if append:
                with path.open('ab') as stream:stream.write(raw)
            else:
                with staged_file(path,overwrite,cancel) as stage:
                    with stage.open('wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        return {'path': str(path), 'written': True, 'success': True, 'bytesWritten': len(raw), 'fileInfo': _file_info(path, path, include_timestamp=include_timestamp)}
    if operation in {'list', 'poll'}:
        limit=byte_limit(cfg.get('maxEntries'));matches=[]
        after, before = _moment(cfg.get('modifiedAfter'), 'Modified after'), _moment(cfg.get('modifiedBefore'), 'Modified before')
        list_type = str(cfg.get('listType') or 'Files and Directories').lower()
        directory,name_filter=path,None
        if not path.exists() and any(token in path.name for token in '*?['):
            # The Input contract accepts "Directory / wildcard", for example C:\in\*.csv.
            directory,name_filter=path.parent,path.name
        if operation=='poll' and not directory.exists():
            # An unavailable folder is not an empty one. Treating it as empty would
            # report every file Deleted and later re-deliver each one as Created.
            raise FileNotFoundError(errno.ENOENT,'Poll directory does not exist',str(directory))
        for item in _scan_matches(directory,str(cfg.get('pattern') or '*'),_boolean(cfg.get('recursive')),cancel):
            check_cancel(cancel)
            if name_filter and not fnmatch.fnmatch(item.name,name_filter):continue
            if list_type=='only files' and not item.is_file() or list_type=='only directories' and not item.is_dir():continue
            try:
                if after is not None or before is not None:
                    modified = item.stat().st_mtime
                    if after is not None and modified < after or before is not None and modified >= before: continue
                info=_file_info(item,path)
            except FileNotFoundError:continue  # Poll/list snapshots can race other writers.
            if limit and len(matches)>=limit:raise ValueError('Directory listing exceeds maximum entries')
            matches.append(info)
        sort_by = str(cfg.get('sortBy') or 'Name').lower()
        key = (lambda item:item['size']) if sort_by=='size' else (lambda item:item['lastModified']) if sort_by=='last modified' else (lambda item:item['fileName'].lower())
        matches.sort(key=key, reverse=str(cfg.get('sortOrder') or 'Ascending').lower() == 'descending')
        if operation == 'list' and not include_timestamp:
            for item in matches:
                item.pop('lastModified', None)
        return {'files': matches, 'count': len(matches),
                **({'eventType': cfg.get('eventType') or 'Created'} if operation == 'poll' else {})}
    if operation == 'delete':
        if not path.exists() and not path.is_symlink() and _boolean(cfg.get('ignoreMissing')): return {'path': str(path), 'deleted': False, 'success': True}
        if path.resolve()==path.resolve().parent:raise ValueError('Deleting a filesystem root is not allowed')
        if path.is_symlink():path.unlink()
        else:shutil.rmtree(path) if path.is_dir() and _boolean(cfg.get('recursive')) else path.rmdir() if path.is_dir() else path.unlink()
        return {'path': str(path), 'deleted': True, 'success': True}
    if operation in {'rename', 'copy'}:
        raw_destination = str(cfg.get('destination') or '').strip()
        if not raw_destination: raise ValueError('Destination path is required')
        destination = Path(raw_destination).expanduser()
        if destination.is_dir() and path.exists() and not path.is_dir():
            destination = destination / path.name  # a file goes into the directory
        source_path, target_path = path.resolve(), destination.resolve()
        if (operation == 'rename' and path.name != destination.name and path.exists()
                and os.path.normcase(str(path.absolute())) == os.path.normcase(str(destination.absolute()))):
            # A case-only rename on a case-insensitive filesystem (Windows) names the same file.
            check_cancel(cancel)
            os.replace(path, destination)
            return {'source': str(path), 'destination': str(destination), 'path': str(destination), 'operation': operation,
                    'success': True, 'fileInfo': _file_info(destination, destination, include_timestamp=include_timestamp)}
        if source_path == target_path or path.exists() and destination.exists() and os.path.samefile(path,destination):
            raise ValueError('Source and destination must be different')
        if path.is_dir() and (source_path in target_path.parents or target_path in source_path.parents):
            raise ValueError('Source and destination directories cannot contain each other')
        if not path.exists(): raise FileNotFoundError(errno.ENOENT, 'No such file or directory', str(path))
        if _boolean(cfg.get('createDirectories')): destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and not _boolean(cfg.get('overwrite')): raise FileExistsError(f'{destination} already exists')
        check_cancel(cancel)
        extra={};overwrite=_boolean(cfg.get('overwrite'))
        if path.is_dir():
            if operation=='rename':extra=_move_tree(path,destination,overwrite,cancel)
            else:
                with tempfile.TemporaryDirectory(prefix='.mina-copy-',dir=destination.parent) as workspace:
                    stage=Path(workspace)/'tree'
                    def copy_entry(source,target):
                        _copy_file(source,target,cancel)
                        (shutil.copystat if _boolean(cfg.get('preserveAttributes'),True) else shutil.copymode)(source,target)
                        return target
                    shutil.copytree(path,stage,symlinks=True,copy_function=copy_entry)
                    extra=_publish_tree(stage,destination,overwrite,cancel)
        elif operation=='rename':
            _move(path,destination,overwrite,cancel)
        else:
            with staged_file(destination,overwrite,cancel) as stage:
                _copy_file(path,stage,cancel)
                (shutil.copystat if _boolean(cfg.get('preserveAttributes'),True) else shutil.copymode)(path,stage)
        return {'source': str(path), 'destination': str(destination), 'path': str(destination), 'operation': operation,
                'success': True, 'fileInfo': _file_info(destination, destination, include_timestamp=include_timestamp),**extra}
    info = _file_info(path, path, include_timestamp=include_timestamp)
    if _boolean(cfg.get('excludeFileContent')): return {'path': str(path), 'fileInfo': info, **info}
    compressed = str(cfg.get('compression') or 'None').lower() == 'gzip'
    limit=byte_limit(cfg.get('maxReadBytes'))
    try:
        with (gzip.open(path,'rb') if compressed else path.open('rb')) as stream: raw=_read_bytes(stream,limit,cancel)
    except (EOFError, zlib.error) as error:
        raise gzip.BadGzipFile(f'{path.name} is not a complete gzip file: {error}') from None
    if str(cfg.get('readAs') or 'Text').lower() == 'binary':
        return {'path': str(path), 'binaryContent': base64.b64encode(raw).decode(), 'textContent': None, 'content':None, 'fileInfo': info, **info}
    text = decode_text(raw, cfg.get('encoding'))
    return {'path': str(path), 'content': text, 'textContent': text, 'fileInfo': info, **info}


def encode_text(text, encoding=None, *, continued=False):
    """Encode file text; appended text does not repeat the byte-order mark."""
    name = str(encoding or 'utf-8').strip() or 'utf-8'
    try: codec = codecs.lookup(name).name
    except LookupError: raise ValueError(f'Unsupported text encoding: {name}') from None
    if continued:
        import sys
        native = 'le' if sys.byteorder == 'little' else 'be'
        codec = {'utf-16': f'utf-16-{native}', 'utf-32': f'utf-32-{native}', 'utf-8-sig': 'utf-8'}.get(codec, codec)
    try: return text.encode(codec)
    except UnicodeEncodeError as error:
        raise ValueError(unencodable(text, name, error)) from None


def decode_text(raw, encoding=None):
    """Decode file bytes exactly: keep CR/LF line endings; drop only a UTF-8 signature."""
    name = str(encoding or 'utf-8').strip() or 'utf-8'
    if not encoding and raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        name = 'utf-16'  # the byte order mark names the encoding when the activity does not
    try:
        codec = codecs.lookup(name).name
    except LookupError:
        raise ValueError(f'Unsupported text encoding: {name}') from None
    try:
        # utf-16/utf-32 already consume their byte-order mark; utf-8-sig does the same for UTF-8.
        return raw.decode('utf-8-sig' if codec == 'utf-8' else codec)
    except UnicodeDecodeError as error:
        raise ValueError(f'File content is not valid {name} text at byte offset {error.start}; '
                         'choose the file\'s encoding or read it as Binary') from None


