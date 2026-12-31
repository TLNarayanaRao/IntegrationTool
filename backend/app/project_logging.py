"""Persistent, per-project runtime logging with bounded automatic rollover."""
from __future__ import annotations
from .json_exact import dumps_exact

import hashlib
import json
import logging
import os
import re
from functools import lru_cache
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import RLock
from time import monotonic

from .store import DATA_DIR, safe_component
from .studio_diagnostics import diagnostics

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 4
_lock = RLock()


class ProjectLogHandler(RotatingFileHandler):
    def append_lines(self, lines: list[str]) -> None:
        if self.stream is None:
            self.stream = self._open()
        self.stream.seek(0, os.SEEK_END)
        size = self.stream.tell()
        pending: list[str] = []
        for text in lines:
            line = text + '\n'
            length = len(text.encode('utf-8')) + len(os.linesep)
            if size and size + length >= self.maxBytes and os.path.isfile(self.baseFilename):
                self.stream.write(''.join(pending))
                pending.clear()
                self.doRollover()
                self.stream = self._open()
                size = 0
            pending.append(line)
            size += length
        self.stream.write(''.join(pending))
        self.flush()


_handlers: dict[tuple[str, Path], ProjectLogHandler] = {}
_MAX_HANDLERS = 128


def log_settings() -> tuple[int, int]:
    max_bytes = max(1024, int(os.getenv("MINA_PROJECT_LOG_MAX_BYTES", DEFAULT_MAX_BYTES)))
    backups = max(1, int(os.getenv("MINA_PROJECT_LOG_BACKUP_COUNT", DEFAULT_BACKUP_COUNT)))
    return max_bytes, backups


def _log_component(project_id: str, project_name: str = "") -> str:
    """Use the current application name for user-facing files.

    The project ID is intentionally immutable because transitions, deployments,
    and saved Studio references depend on it.  It must not, however, leak into
    the folder and filename an operator sees after renaming an application.
    """
    candidate = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(project_name or project_id)).strip(".-")
    try:
        return safe_component(candidate or project_id)
    except ValueError:
        # A valid display name may be a Windows device name (e.g. AUX).
        return safe_component("Project-" + candidate)


def _base_path(project_id: str, project_name: str = "", configured_directory: str = "") -> Path:
    configured = os.path.expandvars(str(configured_directory or "").strip())
    root = Path(configured or os.getenv("MINA_RUNTIME_LOG_DIR", DATA_DIR / "logs")).expanduser()
    if not root.is_absolute():
        root = DATA_DIR / root
    # Every job writes logs; look the folder up on disk again after 30 seconds, not each time.
    return _resolved_path(root, _log_component(project_id, project_name), int(monotonic() // 30))


@lru_cache(maxsize=256)
def _resolved_path(root: Path, safe: str, _period: int) -> Path:
    root = root.resolve()
    target = (root / safe / f"{safe}.log").resolve()
    if target.parent.parent != root:
        raise ValueError("Invalid project log path")
    return target


def _owner_key(identity: str) -> str:
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _select_path(base: Path, project_id: str, *, claim=False) -> Path:
    # Keep the existing display-name path for its first owner. Only a
    # collision needs a suffix. Persist the choice across rollover/restart.
    key = _owner_key(project_id)
    marker = base.parent / ".mina-log-owner"
    try:
        with marker.open("rb") as file:
            owner = file.read(65)
    except FileNotFoundError:
        owner = key.encode("ascii")
        if base.is_file():
            with base.open("rb") as file:
                match = re.match(rb'\s*\{\s*"projectId"\s*:\s*"([A-Za-z0-9_.-]+)"', file.read(4096))
            if match:
                owner = _owner_key(match[1].decode("ascii")).encode("ascii")
        if claim:
            try:
                with marker.open("xb") as file:
                    file.write(owner + (b"L" if base.exists() else b""))
            except FileExistsError:
                with marker.open("rb") as file:
                    owner = file.read(65)
    if owner[:64] == key.encode("ascii"):
        return base
    target = base.with_suffix(f".{key[:24]}.log")
    if target.resolve().parent != base.parent:
        raise ValueError("Invalid project log path")
    return target


def _may_have_legacy_records(base: Path) -> bool:
    try:
        with (base.parent / ".mina-log-owner").open("rb") as marker:
            return marker.read(65).endswith(b"L")
    except FileNotFoundError:
        return True


def project_log_path(project_id: str, project_name: str = "", configured_directory: str = "") -> Path:
    base = _base_path(project_id, project_name, configured_directory)
    with _lock:
        handler = _handlers.get((project_id, base))
        return Path(handler.baseFilename) if handler else _select_path(base, project_id)


def _handler(project_id: str, project_name: str = "", configured_directory: str = "") -> ProjectLogHandler:
    with _lock:
        base = _base_path(project_id, project_name, configured_directory)
        cache_key = (project_id, base)
        existing = _handlers.pop(cache_key, None)
        if existing:
            _handlers[cache_key] = existing
            return existing
        base.parent.mkdir(parents=True, exist_ok=True)
        path = _select_path(base, project_id, claim=True)
        if len(_handlers) >= _MAX_HANDLERS:
            _handlers.pop(next(iter(_handlers))).close()
        max_bytes, backups = log_settings()
        handler = ProjectLogHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8", delay=True)
        _handlers[cache_key] = handler
        return handler


def append_project_logs(project_id: str, project_name: str, entries: list[dict], configured_directory: str = "") -> None:
    if not entries:
        return
    diagnostics.observe_logs(entries)
    lines = []
    for entry in entries:
        # Keep identity first for legacy ownership detection and authoritative
        # even when an activity supplies metadata with the same keys.
        record = {"projectId": project_id, "project": project_name, **entry}
        if "projectId" in entry or "project" in entry:
            record.update(projectId=project_id, project=project_name)
        lines.append(dumps_exact(record, ensure_ascii=False, default=str, separators=(",", ":")))
    with _lock:
        handler = _handler(project_id, project_name, configured_directory)
        try:
            handler.append_lines(lines)
        except (OSError, UnicodeError):
            # Logging failures keep logging's standard reporting behavior.
            record = logging.LogRecord(f"mina.{project_id}", logging.ERROR, "", 0,
                                       "Unable to persist project log batch", (), None)
            handler.handleError(record)


def close_project_log_handlers(project_id: str | None = None) -> None:
    """Release log files, especially before deleting a project on Windows."""
    with _lock:
        for key in list(_handlers):
            if project_id is None or key[0] == project_id:
                _handlers.pop(key).close()


def _reverse_lines(stream):
    """Split on real newlines only. Decode UTF-8 after assembling whole records."""
    stream.seek(0, os.SEEK_END)
    end = stream.tell()
    fragments = []
    while end:
        start = max(0, end - 65536)
        stream.seek(start)
        parts = stream.read(end - start).split(b'\n')
        end = start
        fragments.append(parts.pop())
        if not parts:
            continue
        yield b''.join(reversed(fragments))
        fragments = [parts[0]]
        yield from reversed(parts[1:])
    if fragments:
        yield b''.join(reversed(fragments))


def read_project_logs(project_id: str, project_name: str = "", limit: int = 1000, configured_directory: str = "") -> list[dict]:
    """Stop at the requested number of matching records, newest files first."""
    base = _base_path(project_id, project_name, configured_directory)
    path = project_log_path(project_id, project_name, configured_directory)
    _, backups = log_settings()
    count = max(1, min(limit, 10000))
    entries = []
    # Pre-isolation files may contain records from both projects.
    sources = [path]
    if path != base and _may_have_legacy_records(base):
        sources.append(base)
    for source in sources:
        for index in range(backups + 1):
            candidate = source if not index else source.with_name(f"{source.name}.{index}")
            try:
                with candidate.open("rb") as stream:
                    for raw in _reverse_lines(stream):
                        if not raw:
                            continue
                        line = raw.rstrip(b'\r').decode("utf-8", errors="backslashreplace")
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            row = {"level": "INFO", "kind": "system", "message": line}
                        if not isinstance(row, dict):
                            continue
                        if row.get("projectId", project_id if source == path else None) != project_id:
                            continue
                        entries.append(row)
                        if len(entries) == count:
                            return entries[::-1]
            except OSError:
                continue
    return entries[::-1]


def project_log_info(project_id: str, project_name: str = "", configured_directory: str = "") -> dict:
    path = project_log_path(project_id, project_name, configured_directory)
    max_bytes, backups = log_settings()
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        size = 0  # Rollover may replace the file during an info request.
    return {"path": str(path), "sizeBytes": size, "maxBytes": max_bytes, "backupCount": backups}
