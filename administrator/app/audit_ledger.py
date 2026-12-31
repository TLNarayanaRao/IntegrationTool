"""Append-only, keyed hash-chained audit ledger.

Every Control Plane ``audit()`` event is also appended here as one JSON line:

    {"seq": n, "time": ..., "event": {...}, "prevHash": h(n-1), "hash": h(n)}

``h(n) = HMAC-SHA256(ledger key, h(n-1) + canonical JSON of {seq, time, event})``.
The ledger key is derived from the Control Plane secret key, so editing,
reordering or deleting a line cannot be hidden without that key. Retention
compaction moves the oldest lines into gzip archives and records the hash of
the last removed entry in an anchor file, so the remaining chain still verifies.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import hmac
import io
import json
import os
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import prod_common as pc

GENESIS = "0" * 64
LEDGER_LOCK = threading.Lock()  # lock order: STATE_LOCK (optional) -> LEDGER_LOCK
_TAIL: dict[str, tuple[int, str]] = {}
_KEYS: dict[str, bytes] = {}
DEFAULT_POLICY = {"maxEntries": 100_000, "maxAgeDays": 400, "archiveSegments": 20}


def ledger_file() -> Path:
    return pc.data_path("audit-ledger.jsonl")


def anchor_file() -> Path:
    return pc.data_path("audit-ledger-anchor.json")


def archive_dir() -> Path:
    return pc.data_path("audit-ledger-archive")


def ledger_key() -> bytes:
    """HMAC key derived from the Control Plane secret key (never stored separately)."""
    core = pc.core()
    marker = str(core.DATA_DIR)
    if marker not in _KEYS:
        configured = core.env_value("MINA_ADMIN_SECRET_KEY", "").encode()
        if configured:
            material = configured
        else:
            core.secret_cipher()  # creates the key file on first use
            material = core.KEY_FILE.read_bytes().strip()
        _KEYS[marker] = hashlib.sha256(b"mina-audit-ledger-v1|" + material).digest()
    return _KEYS[marker]


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def entry_hash(key: bytes, previous: str, seq: int, time: str, event: dict[str, Any]) -> str:
    return hmac.new(key, previous.encode() + canonical({"seq": seq, "time": time, "event": event}), hashlib.sha256).hexdigest()


def head_file() -> Path:
    return pc.data_path("audit-ledger-head.json")


def head_mac(key: bytes, seq: int, value: str) -> str:
    return hmac.new(key, f"mina-audit-ledger-head|{seq}|{value}".encode(), hashlib.sha256).hexdigest()


def write_head(key: bytes, seq: int, value: str) -> None:
    """Record the newest entry in a keyed marker beside the ledger.

    The chain alone proves that each line follows the one before it, so
    dropping the newest lines, or the whole file, still verified. The marker
    makes both visible to verify(). Callers hold LEDGER_LOCK."""
    temporary = head_file().with_name(".ledger-head.tmp")
    temporary.write_text(json.dumps({"seq": seq, "hash": value, "mac": head_mac(key, seq, value)}), encoding="utf-8")
    temporary.replace(head_file())


def read_head() -> dict[str, Any] | None:
    try:
        value = json.loads(head_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"seq": -1, "hash": "", "mac": ""}  # unreadable: reported as altered
    return value if isinstance(value, dict) else {"seq": -1, "hash": "", "mac": ""}


def read_anchor() -> dict[str, Any]:
    try:
        value = json.loads(anchor_file().read_text(encoding="utf-8"))
        if isinstance(value, dict) and isinstance(value.get("seq"), int) and isinstance(value.get("hash"), str):
            return value
    except (OSError, ValueError):
        pass
    return {"seq": 0, "hash": GENESIS}


def _last_line(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            block, data = 4096, b""
            while size > 0:
                step = min(block, size)
                size -= step
                stream.seek(size)
                data = stream.read(step) + data
                lines = data.rstrip(b"\n").split(b"\n")
                if len(lines) > 1 or size == 0:
                    return lines[-1].decode("utf-8") if lines[-1] else None
    except OSError:
        return None
    return None


def _tail() -> tuple[int, str]:
    marker = str(ledger_file())
    if marker not in _TAIL:
        anchor = read_anchor()
        line = _last_line(ledger_file())
        tail = (anchor["seq"], anchor["hash"])
        if line:
            try:
                last = json.loads(line)
                tail = (int(last["seq"]), str(last["hash"]))
            except (ValueError, KeyError, TypeError):
                pass
        _TAIL[marker] = tail
    return _TAIL[marker]


def append(event: dict[str, Any]) -> dict[str, Any]:
    key = ledger_key()  # outside LEDGER_LOCK: may take STATE_LOCK
    path = ledger_file()
    with LEDGER_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        seq, previous = _tail()
        seq += 1
        time = str(event.get("time") or pc.stamp())
        # Half an emoji in a name has no UTF-8 form; the event must still reach the ledger.
        clean = json.loads(json.dumps(event, default=str, ensure_ascii=False).encode("utf-8", "replace"))
        record = {"seq": seq, "time": time, "event": clean, "prevHash": previous,
                  "hash": entry_hash(key, previous, seq, time, clean)}
        with path.open("ab") as stream:
            stream.write(canonical(record) + b"\n")
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        try:
            path.chmod(0o600)
        except OSError:
            pass
        _TAIL[str(path)] = (seq, record["hash"])
        try:
            write_head(key, seq, record["hash"])
        except OSError:  # verify() accepts a head marker that lags the ledger
            pass
        return record


def on_audit(event: dict[str, Any]) -> None:
    """Core audit listener. A ledger failure never blocks the audited action."""
    try:
        append(event)
        maybe_compact()
    except Exception:  # pragma: no cover - logged, never raised into the caller
        import logging
        logging.getLogger(__name__).exception("Audit ledger append failed")


def entries() -> Iterator[dict[str, Any]]:
    try:
        with ledger_file().open("r", encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    value = json.loads(line)
                except ValueError:
                    yield {"_corrupt": True, "_line": number}
                    continue
                yield value if isinstance(value, dict) else {"_corrupt": True, "_line": number}
    except FileNotFoundError:
        return


def verify() -> dict[str, Any]:
    key = ledger_key()
    with LEDGER_LOCK:
        anchor = read_anchor()
        head = read_head()
        expected_seq, previous, count, first = anchor["seq"], anchor["hash"], 0, None
        for value in entries():
            if value.get("_corrupt"):
                return {"valid": False, "entries": count, "brokenAtLine": value["_line"], "reason": "Unreadable ledger line",
                        "anchor": anchor}
            seq = value.get("seq")
            if seq != expected_seq + 1:
                return {"valid": False, "entries": count, "brokenAtSeq": seq, "reason": f"Expected sequence {expected_seq + 1}",
                        "anchor": anchor}
            if value.get("prevHash") != previous:
                return {"valid": False, "entries": count, "brokenAtSeq": seq, "reason": "Previous-hash link does not match",
                        "anchor": anchor}
            recomputed = entry_hash(key, previous, seq, str(value.get("time")), value.get("event") or {})
            if not hmac.compare_digest(recomputed, str(value.get("hash"))):
                return {"valid": False, "entries": count, "brokenAtSeq": seq, "reason": "Entry content does not match its hash",
                        "anchor": anchor}
            first = seq if first is None else first
            expected_seq, previous, count = seq, value["hash"], count + 1
            if head and seq == head.get("seq") and value["hash"] != head.get("hash"):
                return {"valid": False, "entries": count, "brokenAtSeq": seq, "reason": "Entry does not match the head marker",
                        "anchor": anchor}
        if head is not None:
            seq, value = head.get("seq"), head.get("hash")
            if (type(seq) is not int or not isinstance(value, str)
                    or not hmac.compare_digest(head_mac(key, seq, value), str(head.get("mac")))):
                return {"valid": False, "entries": count, "reason": "The ledger head marker was altered", "anchor": anchor}
            if expected_seq < seq:
                return {"valid": False, "entries": count, "lastSeq": expected_seq,
                        "reason": f"Ledger entries {expected_seq + 1}-{seq} are missing (truncated or deleted)", "anchor": anchor}
            if seq == anchor["seq"] and value != anchor["hash"]:
                return {"valid": False, "entries": count, "reason": "The compaction anchor does not match the head marker",
                        "anchor": anchor}
        return {"valid": True, "entries": count, "firstSeq": first, "lastSeq": expected_seq if count else anchor["seq"],
                "headHash": previous, "anchor": anchor, "verifiedAt": pc.stamp()}


def policy() -> dict[str, Any]:
    stored = pc.load("audit-ledger-policy.json", {})
    return {**DEFAULT_POLICY, **{key: value for key, value in stored.items() if key in DEFAULT_POLICY}}


_COMPACT_STATE = {"appends": 0}


def maybe_compact() -> None:
    _COMPACT_STATE["appends"] += 1
    if _COMPACT_STATE["appends"] % 200 == 0:
        compact()


def compact(force: bool = False) -> dict[str, Any]:
    """Apply the retention policy: archive and remove the oldest entries."""
    settings = policy()
    cutoff = pc.utcnow() - timedelta(days=int(settings["maxAgeDays"]))
    with LEDGER_LOCK:
        lines = []
        try:
            # One entry per "\n" only. str.splitlines() also splits on U+2028,
            # U+2029 and U+0085, which canonical JSON (ensure_ascii=False) keeps
            # unescaped inside audited text, and so broke entries in two.
            with ledger_file().open("r", encoding="utf-8", newline="") as stream:
                lines = stream.read().split("\n")
        except FileNotFoundError:
            return {"removed": 0}
        lines = [line for line in lines if line.strip()]
        remove = max(0, len(lines) - int(settings["maxEntries"]))
        while remove < len(lines):
            try:
                value = json.loads(lines[remove])
            except ValueError:
                break
            created = pc.parse_time(value.get("time")) if isinstance(value, dict) else None
            if created is None or created >= cutoff:
                break
            remove += 1
        if not remove:
            return {"removed": 0}
        removed, kept = lines[:remove], lines[remove:]
        try:
            last = json.loads(removed[-1])
            first_seq, last_seq, last_hash = int(json.loads(removed[0])["seq"]), int(last["seq"]), str(last["hash"])
        except (ValueError, KeyError, TypeError):
            # Keep a damaged ledger as it is: verification reports it, and removing the lines would hide it.
            return {"removed": 0, "reason": "The oldest entries cannot be read; verify the audit ledger"}
        archive_dir().mkdir(parents=True, exist_ok=True)
        archive = archive_dir() / f"ledger-{first_seq:012d}-{last_seq:012d}.jsonl.gz"
        with gzip.open(archive, "wt", encoding="utf-8") as stream:
            stream.write("\n".join(removed) + "\n")
        segments = sorted(archive_dir().glob("ledger-*.jsonl.gz"))
        for stale in segments[:-int(settings["archiveSegments"])] if int(settings["archiveSegments"]) > 0 else segments:
            stale.unlink(missing_ok=True)
        anchor = {"seq": last_seq, "hash": last_hash, "compactedAt": pc.stamp(),
                  "removedTotal": int(read_anchor().get("removedTotal", 0)) + len(removed)}
        temporary = anchor_file().with_name(".anchor.tmp")
        temporary.write_text(json.dumps(anchor), encoding="utf-8")
        temporary.replace(anchor_file())
        temporary = ledger_file().with_name(".ledger.tmp")
        temporary.write_text("".join(line + "\n" for line in kept), encoding="utf-8")
        temporary.replace(ledger_file())
        return {"removed": len(removed), "archive": archive.name, "anchor": anchor}


def matches(value: dict[str, Any], filters: dict[str, Any]) -> bool:
    event = value.get("event") or {}
    for key in ("action", "actor", "target", "outcome", "teamId"):
        wanted = filters.get(key)
        if wanted and wanted.lower() not in str(event.get(key, "")).lower():
            return False
    moment = pc.parse_time(value.get("time"))
    if filters.get("since") and (moment is None or moment < filters["since"]):
        return False
    if filters.get("until") and (moment is None or moment >= filters["until"]):
        return False
    return True


def spreadsheet_safe(value: Any) -> Any:
    if isinstance(value, str) and (value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


class PolicyRequest(BaseModel):
    maxEntries: int = Field(ge=1000, le=5_000_000)
    maxAgeDays: int = Field(ge=1, le=3650)
    archiveSegments: int = Field(default=20, ge=0, le=1000)


def register(router: APIRouter) -> None:
    def filters(request: Request, action, actor, target, outcome, since, until):
        pc.require_technology(request)
        return {"action": action, "actor": actor, "target": target, "outcome": outcome,
                "since": pc.require_time(since, "since") if since else None,
                "until": pc.require_time(until, "until") if until else None}

    @router.get("/audit-ledger")
    def list_ledger(request: Request, action: str | None = None, actor: str | None = None, target: str | None = None,
                    outcome: str | None = None, since: str | None = None, until: str | None = None,
                    limit: int = 200, offset: int = 0):
        selected = filters(request, action, actor, target, outcome, since, until)
        rows = [value for value in entries() if not value.get("_corrupt") and matches(value, selected)]
        rows.reverse()
        limit = min(max(limit, 1), 1000)
        offset = max(offset, 0)
        return {"total": len(rows), "entries": rows[offset:offset + limit], "policy": policy()}

    @router.get("/audit-ledger/verify")
    def verify_ledger(request: Request):
        pc.require_technology(request)
        return verify()

    @router.get("/audit-ledger/export")
    def export_ledger(request: Request, format: str = "json", action: str | None = None, actor: str | None = None,
                      target: str | None = None, outcome: str | None = None, since: str | None = None, until: str | None = None):
        selected = filters(request, action, actor, target, outcome, since, until)
        if format not in {"json", "csv"}:
            raise HTTPException(422, "Choose json or csv")
        identity = pc.caller(request)
        pc.audit("audit-ledger.export", "audit-ledger", f"format={format}", identity=identity)
        name = f"mina-audit-ledger-{pc.utcnow().strftime('%Y%m%dT%H%M%SZ')}.{format}"
        headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
        if format == "json":
            def json_stream():
                yield '{"format":"mina-audit-ledger","version":1,"anchor":' + json.dumps(read_anchor()) + ',"entries":['
                first = True
                for value in entries():
                    if value.get("_corrupt") or not matches(value, selected):
                        continue
                    yield ("" if first else ",") + json.dumps(value, ensure_ascii=False)
                    first = False
                yield "]}"
            return StreamingResponse(json_stream(), media_type="application/json", headers=headers)

        def csv_stream():
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(("seq", "time", "actor", "teamId", "action", "target", "outcome", "detail", "prevHash", "hash"))
            for value in entries():
                if value.get("_corrupt") or not matches(value, selected):
                    continue
                event = value.get("event") or {}
                writer.writerow([spreadsheet_safe(item) for item in (
                    value.get("seq"), value.get("time"), event.get("actor"), event.get("teamId"), event.get("action"),
                    event.get("target"), event.get("outcome"), event.get("detail"), value.get("prevHash"), value.get("hash"))])
                if buffer.tell() > 65536:
                    yield buffer.getvalue(); buffer.seek(0); buffer.truncate()
            yield buffer.getvalue()
        return StreamingResponse(csv_stream(), media_type="text/csv", headers=headers)

    @router.get("/audit-ledger/policy")
    def get_policy(request: Request):
        pc.require_technology(request)
        return policy()

    @router.put("/audit-ledger/policy")
    def put_policy(payload: PolicyRequest, request: Request):
        identity = pc.require_technology(request)
        value = payload.model_dump()
        pc.save("audit-ledger-policy.json", value)
        pc.audit("audit-ledger.policy", "audit-ledger", json.dumps(value), identity=identity)
        return {**value, "compaction": compact()}
