"""Size-limited log files of deployed applications (shared by the Control Plane and the agent).

Every deployment has two limits: the size of one log file in MB and the number
of files kept per worker instance, the active file included (as Docker's
``max-size`` / ``max-file``). A worker instance therefore never keeps more than
about ``maxFiles x maxFileSizeMb`` of log on disk.

How a worker obeys them depends on its engine:

* Engines that understand ``MINA_LOG_MAX_FILES`` (Python archives exported
  with this release or later) write their log to ``<instance>.log`` and rotate
  it themselves while they run (``<instance>.log.1`` is the newest rotated
  file). ``MINA_LOG_CONSOLE=0`` stops them copying every record to stdout, so
  the stdout/stderr capture (``<instance>.stdout``) holds only output that does
  not go through logging: early start-up errors, crash tracebacks, ``print``.
* Older archives and custom runtime commands only write to stdout. Their
  capture is ``<instance>.log`` itself and is rotated when the worker starts,
  so it can exceed the size limit until the next start or restart.

Settings take effect when a worker instance starts (start, restart, redeploy).
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Any, BinaryIO

DEFAULT_FILE_SIZE_MB = 10
DEFAULT_FILES = 5
MIN_FILE_SIZE_MB = 0.1
MAX_FILE_SIZE_MB = 1024
MAX_FILES = 100
CONSOLE_SUFFIX = ".stdout"
ENGINE_MARKER = b"MINA_LOG_MAX_FILES"
LIMITS = {"minFileSizeMb": MIN_FILE_SIZE_MB, "maxFileSizeMb": MAX_FILE_SIZE_MB, "minFiles": 1, "maxFiles": MAX_FILES}
_ENGINE_CACHE: dict[tuple[str, int, int], bool] = {}


# ------------------------------------------------------------------ settings

def validate(size: Any, files: Any) -> dict[str, Any]:
    """Checked limits; ValueError names the field and the allowed range."""
    if isinstance(size, bool) or not isinstance(size, (int, float)) or not math.isfinite(size) \
            or not MIN_FILE_SIZE_MB <= size <= MAX_FILE_SIZE_MB:
        raise ValueError(f"Log file size must be a number of MB from {MIN_FILE_SIZE_MB} to {MAX_FILE_SIZE_MB}")
    if isinstance(files, bool) or isinstance(files, float) and not files.is_integer() \
            or not isinstance(files, (int, float)) or not 1 <= files <= MAX_FILES:
        raise ValueError(f"Log files kept must be a whole number from 1 to {MAX_FILES}")
    size = round(float(size), 2)
    return {"maxFileSizeMb": int(size) if size.is_integer() else size, "maxFiles": int(files)}


def normalize(value: Any) -> dict[str, Any] | None:
    """Stored limits, or None when they are missing or not valid (hand-edited files)."""
    if not isinstance(value, dict):
        return None
    try:
        return validate(value.get("maxFileSizeMb"), value.get("maxFiles"))
    except ValueError:
        return None


def max_bytes(settings: dict[str, Any]) -> int:
    return max(1024, int(float(settings["maxFileSizeMb"]) * 1024 * 1024))


def engine_rotates(application_dir: Path) -> bool:
    """Whether the archive's engine (``application/main.py``) rotates its own log file."""
    path = Path(application_dir) / "main.py"
    try:
        status = path.stat()
        key = (str(path), status.st_mtime_ns, status.st_size)
        if key not in _ENGINE_CACHE:
            if len(_ENGINE_CACHE) > 256:
                _ENGINE_CACHE.clear()
            _ENGINE_CACHE[key] = ENGINE_MARKER in path.read_bytes()
        return _ENGINE_CACHE[key]
    except OSError:
        return False


def engine_environment(log_path: Path, settings: dict[str, Any]) -> dict[str, str]:
    """Worker environment of an engine that rotates its own log file."""
    return {"MINA_LOG_FILE": str(Path(log_path).resolve()), "MINA_LOG_MAX_BYTES": str(max_bytes(settings)),
            "MINA_LOG_MAX_FILES": str(settings["maxFiles"]),
            "MINA_LOG_BACKUP_COUNT": str(max(0, settings["maxFiles"] - 1)), "MINA_LOG_CONSOLE": "0"}


def console_path(log_path: Path) -> Path:
    """``<instance>.stdout`` next to ``<instance>.log``."""
    log_path = Path(log_path)
    return log_path.with_name(log_path.name.removesuffix(".log") + CONSOLE_SUFFIX)


# --------------------------------------------------------------------- files

def _rotated_index(base: Path, candidate: Path) -> int | None:
    match = re.fullmatch(re.escape(base.name) + r"\.([1-9][0-9]{0,3})", candidate.name)
    return int(match.group(1)) if match else None


def family(path: Path) -> list[Path]:
    """``path`` and its rotated files, newest first; symbolic links are skipped."""
    path = Path(path)
    rotated = []
    try:
        for candidate in path.parent.glob(path.name + ".*"):
            index = _rotated_index(path, candidate)
            if index is not None and not candidate.is_symlink() and candidate.is_file():
                rotated.append((index, candidate))
    except OSError:
        pass
    output = [path] if path.is_file() and not path.is_symlink() else []
    return output + [candidate for _index, candidate in sorted(rotated)]


def rotate_at_start(path: Path, limit: int, files: int) -> None:
    """Before a worker opens ``path``: drop rotated files beyond ``files`` and rotate an oversized file.

    No process writes the file at this point, so renames do not race a writer."""
    path = Path(path)
    files = max(1, int(files))
    for candidate in family(path)[1:]:
        if (_rotated_index(path, candidate) or 0) > files - 1:
            candidate.unlink(missing_ok=True)
    try:
        if path.stat().st_size <= limit:
            return
    except FileNotFoundError:
        return
    if files == 1:
        path.unlink(missing_ok=True)
        return
    for index in range(files - 2, 0, -1):
        source = path.with_name(f"{path.name}.{index}")
        if source.is_file():
            source.replace(path.with_name(f"{path.name}.{index + 1}"))
    path.replace(path.with_name(path.name + ".1"))


def open_shared(path: Path) -> BinaryIO:
    """Open for reading without blocking a writer's rotation.

    Python opens files on Windows without FILE_SHARE_DELETE, so a worker could
    not rename a log while the Control Plane read it. This handle allows it."""
    if os.name != "nt":
        return open(path, "rb")
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateFileW
        create.restype = wintypes.HANDLE
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                           wintypes.DWORD, wintypes.HANDLE]
        handle = create(str(path), 0x80000000, 0x7, None, 3, 0x80, None)  # GENERIC_READ, share all, OPEN_EXISTING
        if handle in (None, wintypes.HANDLE(-1).value):
            error = ctypes.get_last_error()
            if error in (2, 3):
                raise FileNotFoundError(2, "No such file", str(path))
            raise OSError(error, ctypes.FormatError(error), str(path))
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        except OSError:
            kernel32.CloseHandle(handle)
            raise
        return os.fdopen(descriptor, "rb")
    except (ImportError, AttributeError):
        return open(path, "rb")


def tail_text(path: Path, budget: int) -> str:
    """The last ``budget`` bytes of ``path`` and its rotated files, oldest line first.

    Starts in the middle of a file only at a line boundary."""
    pieces: list[str] = []
    remaining = max(1, int(budget))
    for candidate in family(path):
        try:
            with open_shared(candidate) as stream:
                size = os.fstat(stream.fileno()).st_size
                take = min(size, remaining)
                stream.seek(size - take)
                data = stream.read(take)
        except FileNotFoundError:
            continue  # rotated between listing and reading
        if not data:
            continue
        # A library may print in the Windows code page: such a byte shows as \xe9 instead of vanishing.
        text = data.decode("utf-8", errors="backslashreplace")
        if take < size:
            text = text.partition("\n")[2]
        if text and not text.endswith("\n"):
            text += "\n"
        pieces.append(text)
        remaining -= len(data)
        if remaining <= 0:
            break
    return "".join(reversed(pieces))


def tail_lines(path: Path, budget: int) -> list[str]:
    text = tail_text(path, budget)
    # Split on "\n" only: str.splitlines() also splits on U+2028/U+0085 that
    # JSON records keep inside logged values (a logged value could pose as a record).
    return [line.removesuffix("\r") for line in text.removesuffix("\n").split("\n")] if text else []


def signature(path: Path) -> tuple:
    """Changes whenever a file of the family changes (cache key)."""
    output = []
    for candidate in family(path):
        try:
            status = candidate.stat()
        except OSError:
            continue
        output.append((candidate.name, status.st_mtime_ns, status.st_size))
    return tuple(output)


def instance_files(directory: Path, instance_prefix: str) -> list[Path]:
    """Log, console capture, heartbeat, launch marker, Starter Task choice and rotated files of ``<prefix>-<n>`` worker instances."""
    pattern = re.compile(re.escape(instance_prefix) + r"-[0-9]+(?:\.log|" + re.escape(CONSOLE_SUFFIX) +
                         r")(?:\.[0-9]{1,4}|\.rotating)?|" + re.escape(instance_prefix) + r"-[0-9]+\.(?:heartbeat|launched|starters|starters-status)")
    try:
        return [path for path in Path(directory).iterdir() if pattern.fullmatch(path.name) and not path.is_dir()]
    except OSError:
        return []
