"""Centralized log search and live tail across deployments and Data Planes.

Sources are the logs the Control Plane already holds:

* ``localhost`` workers: the tail (``MAX_TAIL_BYTES``) of each instance log
  file below ``LOGS_DIR``, continued into its rotated files (``<log>.1`` ...)
  when the active file is shorter, and the console capture (``<instance>.stdout``)
  of workers whose engine writes the log file itself;
* remote Data Planes: the log tails agents send with each deployment report
  (``remote-logs/<deployment>.json``, up to 200 lines per instance).

Lines are parsed once per file version (bounded LRU cache) into time, level,
kind, Task, activity, correlation id and message. Structured (JSON) lines
written by the MINA engine are understood; plain lines get the level from a
``LEVEL`` word. Lines without a timestamp (stack traces) take the time of the
line before them.

Every returned line is redacted: values of credential-like keys, bearer
tokens and URL user information are replaced by ``***``. Search is read-only
and limited to the caller's visible deployments; exports are audited.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import log_files
from . import prod_common as pc

MAX_TAIL_BYTES = 2 * 1024 * 1024
MAX_LINE_CHARS = 4000
MAX_RESULTS = 1000
MAX_EXPORT = 10000
MAX_DEPLOYMENTS = 300
CACHE_FILES = 64
LEVELS = {"TRACE": 5, "DEBUG": 10, "INFO": 20, "NOTICE": 25, "WARNING": 30, "WARN": 30, "ERROR": 40, "SEVERE": 40,
          "CRITICAL": 50, "FATAL": 50}
CANONICAL = {"WARN": "WARNING", "SEVERE": "ERROR", "FATAL": "CRITICAL", "NOTICE": "INFO", "TRACE": "DEBUG"}

SECRET_KEY = re.compile(r"pass(word|wd)?|pwd|secret|token|api[_-]?key|authori[sz]ation|access[_-]?key|private[_-]?key|"
                        r"credential|client[_-]?secret|session[_-]?id|cookie|signature", re.I)
_ASSIGNMENT = re.compile(r"(?i)((?:pass(?:word|wd)?|pwd|secret|token|api[_-]?key|authori[sz]ation|"
                         r"access[_-]?key|private[_-]?key|credential|client[_-]?secret|cookie|signature)(?:\\?[\"'])?\s*[:=]\s*)"
                         # A quoted value ends at its own closing quote (or the end of a cut line), not at a "," or ";" inside it.
                         r"(?:(?P<escaped>\\[\"'])(?:(?!(?P=escaped)).)+(?P<escaped_end>(?P=escaped))?"
                         r"|(?P<quote>[\"'])(?:\\.|(?!(?P=quote))[^\\])+(?P<quote_end>(?P=quote))?"
                         r"|[^\"'\s,;&}]+)", re.S)
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,60}://)[^/\s:@]*:[^/\s]+@")
_LEVEL_WORD = re.compile(r"\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|SEVERE|CRITICAL|FATAL)\b")
_LEADING_TIME = re.compile(r"^\s*\[?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)")

_CACHE: "OrderedDict[tuple, list[dict[str, Any]]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


# ------------------------------------------------------------------ redaction

def redact_text(value: str) -> str:
    value = _USERINFO.sub(r"\1***@", value)
    value = _BEARER.sub(lambda match: f"{match.group(1)} ***", value)
    return _ASSIGNMENT.sub(lambda match: (f"{match.group(1)}{match['escaped'] or match['quote'] or ''}***"
                                          f"{match['escaped_end'] or match['quote_end'] or ''}"), value)


def redact_value(value: Any, depth: int = 0) -> Any:
    """Mask credential-like keys in a JSON value (recursively, bounded)."""
    if depth > 12:
        return "…"
    if isinstance(value, dict):
        return {str(key): ("***" if SECRET_KEY.search(str(key)) and item not in (None, "") else redact_value(item, depth + 1))
                for key, item in list(value.items())[:500]}
    if isinstance(value, list):
        return [redact_value(item, depth + 1) for item in value[:500]]
    if isinstance(value, str):
        return redact_text(value)
    return value


# -------------------------------------------------------------------- parsing

def _level(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    if text in LEVELS:
        return CANONICAL.get(text, text)
    return None


def _time(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace(",", ".")
    if len(text) >= 19 and text[10] == " ":
        text = text[:10] + "T" + text[11:]
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)  # worker loggers without an offset write UTC
        return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except (ValueError, OverflowError):  # OverflowError: year 1 or 9999 with an offset that leaves the calendar
        return None


def parse_line(line: str) -> dict[str, Any]:
    """Structured fields of one log line; the message and raw text are redacted."""
    line = line[:MAX_LINE_CHARS]
    entry: dict[str, Any] = {"time": None, "level": None, "kind": None, "taskId": None, "activityId": None,
                             "correlationId": None, "message": None}
    marker = line.find("{")
    document = None
    if marker >= 0 and line.rstrip().endswith("}"):
        try:
            document = json.loads(line[marker:])
        except (ValueError, RecursionError):
            document = None
    prefix = line[:marker] if document is not None else line
    if isinstance(document, dict):
        entry.update(time=_time(document.get("time") or document.get("timestamp") or document.get("@timestamp")),
                     level=_level(document.get("level") or document.get("levelname") or document.get("severity")),
                     kind=pc.text(document.get("kind"), 40) or None, taskId=pc.text(document.get("taskId"), 160) or None,
                     activityId=pc.text(document.get("activityId") or document.get("runtimeActivityId"), 160) or None,
                     correlationId=pc.text(document.get("correlationId") or document.get("runId"), 250) or None,
                     message=redact_text(pc.text(document.get("message") or document.get("msg") or document.get("event"), 2000)) or None)
        raw = (prefix + json.dumps(redact_value(document), ensure_ascii=False, default=str))[:MAX_LINE_CHARS]
    else:
        raw = redact_text(line)
        entry["message"] = raw.strip()[:2000] or None
    if entry["time"] is None:
        match = _LEADING_TIME.match(prefix)
        if match:
            entry["time"] = _time(match.group(1))
    if entry["level"] is None:
        match = _LEVEL_WORD.search(prefix[:200])
        if match:
            entry["level"] = _level(match.group(1))
    entry["raw"] = raw
    return entry


def parse_lines(lines: list[str]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    previous_time = previous_level = None
    for line in lines:
        if not line.strip():
            continue
        entry = parse_line(line)
        if entry["time"] is None:
            entry["time"], entry["inferredTime"] = previous_time, previous_time is not None
            entry["level"] = entry["level"] or previous_level  # a traceback line belongs to the record above
        previous_time, previous_level = entry["time"] or previous_time, entry["level"] or previous_level
        output.append(entry)
    return output


# -------------------------------------------------------------------- sources

def _cached(key: tuple, build) -> list[dict[str, Any]]:
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    value = build()
    with _CACHE_LOCK:
        _CACHE[key] = value
        while len(_CACHE) > CACHE_FILES:
            _CACHE.popitem(last=False)
    return value


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _read_tail(path: Path) -> list[str]:
    # The newest MAX_TAIL_BYTES of the log and its rotated files (<log>.1 ...), oldest
    # line first. Split on "\n" only (see main.deployment_logs): U+2028 inside JSON values is not a line break.
    return log_files.tail_lines(path, MAX_TAIL_BYTES)


def local_sources(item: dict[str, Any]) -> list[tuple[str, Path, str]]:
    """(instance id, log path, kind) of localhost workers: the log and, if any, the console capture."""
    root = pc.core().LOGS_DIR
    output = []
    for instance in item.get("instances") or []:
        for field, kind, suffix in (("log", "worker-log", ""), ("consoleLog", "worker-console", " console")):
            if not instance.get(field):
                continue
            path = Path(str(instance.get(field)))
            try:
                if path.is_symlink() or root.resolve() not in path.resolve().parents or not log_files.family(path):
                    continue
            except OSError:
                continue
            output.append((str(instance.get("id") or "local") + suffix, path, kind))
    return output


def entries_for(item: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parsed log entries of one deployment and a description of the sources read."""
    entries: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    base = {"deploymentId": item["id"], "application": item.get("application"), "environment": item.get("environment"),
            "dataPlaneId": pc.plane_of(item)}
    for instance_id, path, kind in local_sources(item):
        try:
            parsed = _cached(("file", str(path), log_files.signature(path)), lambda path=path: parse_lines(_read_tail(path)))
        except OSError:
            continue  # rotated between listing and reading
        sources.append({**base, "instanceId": instance_id, "kind": kind, "lines": len(parsed)})
        entries.extend({**entry, **base, "instanceId": instance_id} for entry in parsed)
    remote = pc.core().load_remote_logs(item)
    for group in remote if isinstance(remote, list) else []:
        if not isinstance(group, dict) or not isinstance(group.get("lines"), list):
            continue
        instance_id = pc.text(group.get("instanceId"), 160) or "remote"
        lines = [str(line)[:MAX_LINE_CHARS] for line in group["lines"][-200:]]
        digest = hashlib.sha1("\n".join(lines).encode("utf-8", "replace")).hexdigest()
        parsed = _cached(("remote", item["id"], instance_id, digest), lambda lines=lines: parse_lines(lines))
        sources.append({**base, "instanceId": instance_id, "kind": "agent-tail", "lines": len(parsed)})
        entries.extend({**entry, **base, "instanceId": instance_id} for entry in parsed)
    return entries, sources


def _newest(entry: dict[str, Any]) -> tuple[str, int]:
    return entry.get("time") or "", entry["ordinal"]


def _entry_id(entry: dict[str, Any], ordinal: int) -> str:
    text = f"{entry['deploymentId']}|{entry['instanceId']}|{ordinal}|{entry.get('raw')}"
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:20]


# --------------------------------------------------------------------- search

def search(deployments: list[dict[str, Any]], *, level: str | None = None, q: str | None = None,
           correlation_id: str | None = None, task_id: str | None = None, instance_id: str | None = None,
           since: datetime | None = None, until: datetime | None = None, limit: int = 200) -> dict[str, Any]:
    minimum = LEVELS.get(str(level or "").upper(), 0)
    needle = (q or "").strip().lower()[:200]
    correlation = (correlation_id or "").strip()[:250]
    since_text = since.astimezone(timezone.utc).isoformat(timespec="milliseconds") if since else None
    until_text = until.astimezone(timezone.utc).isoformat(timespec="milliseconds") if until else None
    matched: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    levels: dict[str, int] = {}
    scanned = total = 0
    limit = max(1, min(int(limit), MAX_EXPORT))
    for item in deployments[:MAX_DEPLOYMENTS]:
        entries, item_sources = entries_for(item)
        sources.extend(item_sources)
        item_matches: list[dict[str, Any]] = []
        for ordinal, entry in enumerate(entries):
            scanned += 1
            if instance_id and entry["instanceId"] != instance_id:
                continue
            if minimum and LEVELS.get(entry.get("level") or "", 0) < minimum:
                continue
            if correlation and correlation not in str(entry.get("correlationId") or "") and correlation not in entry["raw"]:
                continue
            if task_id and entry.get("taskId") != task_id:
                continue
            if since_text and (entry.get("time") is None or entry["time"] < since_text):
                continue
            if until_text and (entry.get("time") is None or entry["time"] >= until_text):
                continue
            if needle and needle not in entry["raw"].lower():
                continue
            name = entry.get("level") or "UNKNOWN"
            levels[name] = levels.get(name, 0) + 1
            item_matches.append({**entry, "ordinal": ordinal})
        total += len(item_matches)
        # Only the newest ``limit`` lines of a deployment can make the result: bounds memory on large estates.
        matched.extend(heapq.nlargest(limit, item_matches, key=_newest))
    # Newest first; lines without any time sort last, in file order.
    matched = heapq.nlargest(limit, matched, key=_newest)
    for entry in matched:
        entry["id"] = _entry_id(entry, entry["ordinal"])
    return {"entries": matched, "total": total, "truncated": total > limit, "scannedLines": scanned,
            "levels": levels, "sources": sources, "deploymentsScanned": min(len(deployments), MAX_DEPLOYMENTS),
            "deploymentsSkipped": max(0, len(deployments) - MAX_DEPLOYMENTS), "time": pc.utcnow().isoformat()}


def export_lines(entries: list[dict[str, Any]], fmt: str):
    """NDJSON or plain-text rows of redacted entries, oldest first (a generator for streaming)."""
    for entry in reversed(entries):
        if fmt == "ndjson":
            yield json.dumps({key: entry.get(key) for key in ("time", "level", "deploymentId", "application", "environment",
                                                             "dataPlaneId", "instanceId", "taskId", "activityId",
                                                             "correlationId", "message", "raw")}, ensure_ascii=False) + "\n"
        else:
            yield f"{entry.get('time') or '-'} {entry.get('level') or '-'} [{entry.get('application')}/{entry.get('instanceId')}] {entry.get('raw')}\n"
