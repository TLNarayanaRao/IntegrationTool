"""Control Plane state backup and restore (disaster recovery).

A backup is a zip with ``backup-manifest.json`` (format, version, SHA-256 of
every member) and the Control Plane state files: inventory JSON, encrypted
deployment secrets, lookup overrides and the production-runtime state
(rollouts, promotions, alert rules, ledger ...). Package archives are
included on request. The secret key (``.secret.key``) is never included:
restore onto a Control Plane that has the same key or MINA_ADMIN_SECRET_KEY,
or re-enter secrets afterwards.

Restore validates the archive first (``dryRun``), refuses while worker
operations or staged rollouts are in progress, takes a safety snapshot, then
replaces the files atomically. Scheduled snapshots are kept in
``<data>/backups`` (MINA_ADMIN_BACKUP_INTERVAL_HOURS, MINA_ADMIN_BACKUP_KEEP).
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import re
import sqlite3
import time
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from . import audit_ledger, notifications, rollouts
from . import prod_common as pc

FORMAT = "mina-control-plane-backup"
MANIFEST = "backup-manifest.json"
EXCLUDED_ROOT = {".secret.key"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,200}$")
TEMPORARY = re.compile(r"\.[0-9a-f]{32}\.tmp")
LOG = logging.getLogger(__name__)
MAX_RESTORE_BYTES = 2 * 1024 * 1024 * 1024
LOOP = {"lastRun": None}
FIRST_DELAY_SECONDS = 60  # an overdue scheduled backup, after the start of the Control Plane
RETRY_SECONDS = 3600  # after a failed one, unless the interval is shorter
SQLITE_SIDE_FILES = ("-journal", "-wal", "-shm")  # belong to a running transaction, may vanish at any time


def backups_dir() -> Path:
    return pc.core().DATA_DIR / "backups"


def members(include_packages: bool) -> list[tuple[str, Path]]:
    root = pc.core().DATA_DIR
    output = []
    for path in sorted(root.glob("*.json")):
        if path.is_file() and not path.is_symlink() and path.name not in EXCLUDED_ROOT:
            output.append((path.name, path))
    trees = ["lookup-overrides", "production"] + (["packages", "integration-libraries"] if include_packages else [])
    for tree in trees:
        base = root / tree
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            # Packages keep their dot files: a restored package must be complete.
            if tree == "production" and path.name.endswith(SQLITE_SIDE_FILES):
                continue
            if path.is_file() and not path.is_symlink() and not (path.name.startswith(".") if tree != "packages" else TEMPORARY.fullmatch(path.name)):
                output.append((path.relative_to(root).as_posix(), path))
    return output


def safe_member(name: str) -> bool:
    parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or "\\" in name or any(part in {"", ".", ".."} for part in name.split("/")):
        return False
    try:
        pc.core().checked_name(name)  # what a package upload accepts can be restored
    except ValueError:
        return False
    if len(parts) == 1:
        return bool(NAME.fullmatch(name)) and name.endswith(".json") and name not in EXCLUDED_ROOT and name != MANIFEST
    return parts[0] in {"lookup-overrides", "production", "packages", "integration-libraries"}


def content(path: Path) -> bytes:
    """The bytes of a state file. A SQLite database is copied by SQLite: other
    threads write to it without the state lock, and a plain copy could be torn."""
    if path.suffix != ".sqlite3":
        return path.read_bytes()
    try:
        with closing(sqlite3.connect(str(path), timeout=15)) as source, closing(sqlite3.connect(":memory:")) as copy:
            source.backup(copy)
            return copy.serialize()
    except sqlite3.DatabaseError:
        LOG.warning("%s is not a readable database; the backup holds the file as it is", path.name)
        return path.read_bytes()


def write_backup(destination: Path | io.BytesIO, include_packages: bool, actor: str) -> dict[str, Any]:
    core = pc.core()
    with core.STATE_LOCK:  # a consistent snapshot of the state files
        flush = getattr(core, "flush_heartbeats", None)
        if flush is not None:
            flush()  # heartbeats kept in memory belong in the backup
        files = members(include_packages)
        digests: dict[str, str] = {}
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, path in files:
                data = content(path)
                digests[name] = hashlib.sha256(data).hexdigest()
                archive.writestr(name, data)
            manifest = {"format": FORMAT, "version": 1, "controlPlaneVersion": core.ADMIN_VERSION, "createdAt": pc.stamp(),
                        "createdBy": actor, "includesPackages": include_packages, "files": digests,
                        "note": "The secret key is not included. Restore onto a Control Plane with the same key."}
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
    return manifest


def snapshot(include_packages: bool, actor: str, reason: str) -> dict[str, Any]:
    directory = backups_dir()
    directory.mkdir(parents=True, exist_ok=True)
    name = f"control-plane-{pc.utcnow().strftime('%Y%m%dT%H%M%S%fZ')}-{reason}.zip"
    temporary = directory / f".{name}.tmp"
    for leftover in directory.glob(".control-plane-*.zip.tmp"):  # of a Control Plane that was killed meanwhile
        try:
            if time.time() - leftover.stat().st_mtime > 3600:
                leftover.unlink()
        except OSError:
            pass
    try:
        manifest = write_backup(temporary, include_packages, actor)
        temporary.replace(directory / name)
    except BaseException:  # a full disk must not be filled further by every attempt
        temporary.unlink(missing_ok=True)
        raise
    keep = pc.env_int("MINA_ADMIN_BACKUP_KEEP", 7, 1)
    for stale in sorted(directory.glob("control-plane-*.zip"))[:-keep]:
        stale.unlink(missing_ok=True)
    return {"name": name, "files": len(manifest["files"]), "createdAt": manifest["createdAt"]}


def inspect(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        manifest = json.loads(archive.read(MANIFEST))
    except (KeyError, ValueError) as error:
        raise HTTPException(400, "This is not a Control Plane backup (backup-manifest.json is missing)") from error
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or manifest.get("version") != 1:
        raise HTTPException(400, "Unsupported backup format")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise HTTPException(400, "The backup lists no files")
    names = {info.filename for info in archive.infolist()} - {MANIFEST}
    if names != set(files):
        raise HTTPException(400, "The backup's files do not match its manifest")
    total = 0
    for name in files:
        if not safe_member(name):
            raise HTTPException(400, f"Unsafe path in backup: {name[:120]}")
        info = archive.getinfo(name)
        total += info.file_size
        if total > MAX_RESTORE_BYTES:
            raise HTTPException(413, "The backup expands beyond the restore limit")
        if hashlib.sha256(archive.read(name)).hexdigest() != files[name]:
            raise HTTPException(400, f"Checksum mismatch for {name}")
        if name.endswith(".json"):
            try:
                json.loads(archive.read(name))
            except ValueError as error:
                raise HTTPException(400, f"{name} is not valid JSON") from error
    return manifest


def unreadable_secrets(archive: zipfile.ZipFile, manifest: dict[str, Any]) -> int:
    """Deployments whose secrets in the backup this Control Plane's key cannot decrypt."""
    if "secrets.json" not in manifest["files"]:
        return 0
    try:
        stored = json.loads(archive.read("secrets.json"))
        cipher = pc.core().secret_cipher()
    except (KeyError, ValueError):
        return 0
    count = 0
    for values in (stored.values() if isinstance(stored, dict) else []):
        for value in (values.values() if isinstance(values, dict) else []):
            try:
                cipher.decrypt(str(value).encode())
            except Exception:  # InvalidToken, or a value that is not a token at all
                count += 1
                break
    return count


def secret_warnings(count: int) -> list[str]:
    return [f"{count} deployment(s) have secrets this Control Plane's secret key cannot decrypt. Restore onto a Control "
            "Plane with the original key (or MINA_ADMIN_SECRET_KEY), or re-enter those secrets after restoring."] if count else []


def stale_members(manifest: dict[str, Any]) -> list[tuple[str, Path]]:
    """Current state files the backup does not contain.

    Restore used to leave them in place, mixing newer state (alert rules,
    SLOs, rollouts, a newer ledger head ...) into the restored point in time.
    Package archives are never removed: a backup without packages restores
    state only, and the safety snapshot does not hold packages."""
    return [(name, path) for name, path in members(False) if name not in manifest["files"]]


def restore(archive: zipfile.ZipFile, manifest: dict[str, Any], actor: str) -> dict[str, Any]:
    core = pc.core()
    root = core.DATA_DIR
    with core.STATE_LOCK:
        if any(core.rollout_active(item) for item in core.read_json(core.DEPLOYMENTS_FILE, [])):
            raise HTTPException(409, "A worker operation is in progress; retry when it completes")
        if any(value.get("status") in rollouts.ACTIVE for value in rollouts.rollouts()):
            raise HTTPException(409, "Abort or finish active staged rollouts before restoring")
        unreadable = unreadable_secrets(archive, manifest)
        safety = snapshot(False, actor, "pre-restore")
        written = 0
        staged: list[tuple[str, Path, Path]] = []
        try:  # everything is on disk before the first file is replaced: a full disk must not leave half of the old state
            for name in manifest["files"]:
                target = root / PurePosixPath(name)
                if not target.resolve().is_relative_to(root.resolve()):
                    raise HTTPException(400, f"Unsafe path in backup: {name[:120]}")
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(f".{target.name}.restore")
                staged.append((name, target, temporary))
                temporary.write_bytes(archive.read(name))
        except BaseException as error:
            for _name, _target, temporary in staged:
                temporary.unlink(missing_ok=True)
            if isinstance(error, OSError):
                raise HTTPException(507, f"The backup could not be written ({error.strerror or error}); nothing was restored") from error
            raise
        for name, target, temporary in staged:
            if name.endswith(".sqlite3"):
                for suffix in SQLITE_SIDE_FILES:  # a journal of the old database would damage the restored one
                    target.with_name(target.name + suffix).unlink(missing_ok=True)
            temporary.replace(target)
            written += 1
        removed = []
        with audit_ledger.LEDGER_LOCK:
            for name, path in stale_members(manifest):
                path.unlink(missing_ok=True)
                removed.append(name)
            audit_ledger._TAIL.clear()  # the ledger file may have changed under its cache
    return {"restored": written, "removed": removed[:200], "safetySnapshot": safety["name"],
            "unreadableSecrets": unreadable, "warnings": secret_warnings(unreadable),
            "next": "Restart the Control Plane so background workers reload the restored state."}


def first_delay(interval: float) -> float:
    """Seconds until the next scheduled backup, counted from the newest one and not from the start:
    a Control Plane restarted more often than the interval never made any."""
    newest = max((path.name for path in backups_dir().glob("control-plane-*-scheduled.zip")), default="")
    match = re.match(r"control-plane-(\d{8}T\d{6})", newest)
    if not match:
        return min(interval, FIRST_DELAY_SECONDS)
    age = (pc.utcnow() - datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)).total_seconds()
    return min(interval, max(FIRST_DELAY_SECONDS, interval - age))


def scheduled_backup() -> bool:
    """One scheduled backup. Channels that receive "backup" are told the result; a failure that goes on is told once."""
    try:
        result = snapshot(False, "scheduler", "scheduled")
    except Exception as error:
        LOG.exception("Scheduled Control Plane backup failed")
        if LOOP["lastRun"] != "FAILED":
            notifications.notify("backup", "Control Plane backup failed", severity="critical",
                                 text=f"The scheduled backup could not be written: {type(error).__name__}: {error}")
        LOOP["lastRun"] = "FAILED"
        return False
    LOOP["lastRun"] = "CREATED"
    notifications.notify("backup", "Control Plane backup created", text="The scheduled backup of the Control Plane state is complete.",
                         fields={"Backup": result["name"], "Files": result["files"]})
    return True


async def loop() -> None:
    hours = pc.env_int("MINA_ADMIN_BACKUP_INTERVAL_HOURS", 0, 0)
    if not hours:
        return
    delay = first_delay(hours * 3600)
    while True:
        await asyncio.sleep(delay)
        done = await asyncio.to_thread(scheduled_backup)
        delay = hours * 3600 if done else min(hours * 3600, RETRY_SECONDS)


def register(router: APIRouter) -> None:
    @router.get("/backups")
    def list_backups(request: Request):
        pc.require_technology(request)
        directory = backups_dir()
        values = []
        for path in sorted(directory.glob("control-plane-*.zip"), reverse=True) if directory.is_dir() else []:
            values.append({"name": path.name, "bytes": path.stat().st_size})
        return {"backups": values, "intervalHours": pc.env_int("MINA_ADMIN_BACKUP_INTERVAL_HOURS", 0, 0),
                "keep": pc.env_int("MINA_ADMIN_BACKUP_KEEP", 7, 1)}

    @router.post("/backups")
    def create_backup(request: Request, includePackages: bool = False):
        identity = pc.require_technology(request)
        result = snapshot(includePackages, identity.get("name"), "manual")
        pc.audit("control-plane.backup", result["name"], f"{result['files']} files", identity=identity)
        return result

    @router.get("/backups/{name}")
    def download_backup(name: str, request: Request):
        identity = pc.require_technology(request)
        if not re.fullmatch(r"control-plane-[0-9TZ]+-[a-z-]+\.zip", name):
            raise HTTPException(404, "Backup not found")
        path = backups_dir() / name
        if not path.is_file():
            raise HTTPException(404, "Backup not found")
        pc.audit("control-plane.backup.download", name, identity=identity)
        return FileResponse(path, media_type="application/zip", filename=name, headers={"Cache-Control": "no-store"})

    @router.post("/backups/restore")
    def restore_backup(request: Request, file: UploadFile = File(...), dryRun: bool = True):
        identity = pc.require_technology(request)
        file.file.seek(0, io.SEEK_END)
        if file.file.tell() > MAX_RESTORE_BYTES:
            raise HTTPException(413, "Backup exceeds the restore limit")
        file.file.seek(0)
        try:
            with zipfile.ZipFile(file.file) as archive:
                manifest = inspect(archive)
                if dryRun:
                    current = {name for name, _ in members(bool(manifest.get("includesPackages")))}
                    unreadable = unreadable_secrets(archive, manifest)
                    return {"valid": True, "dryRun": True, "createdAt": manifest.get("createdAt"),
                            "controlPlaneVersion": manifest.get("controlPlaneVersion"), "files": len(manifest["files"]),
                            "replaces": sorted(set(manifest["files"]) & current)[:200],
                            "adds": sorted(set(manifest["files"]) - current)[:200],
                            "removes": sorted(name for name, _ in stale_members(manifest))[:200],
                            "unreadableSecrets": unreadable, "warnings": secret_warnings(unreadable)}
                result = restore(archive, manifest, identity.get("name"))
        except zipfile.BadZipFile as error:
            raise HTTPException(400, "The upload is not a zip archive") from error
        pc.audit("control-plane.restore", file.filename or "backup", f"{result['restored']} files; safety {result['safetySnapshot']}",
                 identity=identity)
        return result
