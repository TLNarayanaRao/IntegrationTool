"""Tracked fields (business keys) on the worker-log wire.

Workers write a job's tracked fields on its lifecycle log entry
(``{"kind": "lifecycle", "trackedFields": [...], "correlationId": ...}``).
The log collectors (Control Plane for localhost, the Windows/Kubernetes agent
and the Linux remote agent) turn that entry into a ``{"kind": "tracked"}``
event inside the activity-timing batch. Control Planes that predate tracked
fields ignore the event (it is not an ``activity``/``event`` timing) and
agents that predate them never send it, so both directions stay compatible.

Everything here is standard library only: agents import it.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

MAX_FIELDS = 20
MAX_VALUE_CHARS = 200
NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_.-]{0,63}$')
DIGEST = re.compile(r'^[0-9a-f]{64}$')


def _time(value) -> str | None:
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if moment.tzinfo is None:
            return None
        return moment.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except (TypeError, ValueError, OverflowError):
        return None


def clean_fields(raw) -> list[dict]:
    """Keep only well-formed, bounded fields (input from workers and agents is untrusted)."""
    if not isinstance(raw, list):
        return []
    fields, seen = [], set()
    for item in raw[:MAX_FIELDS * 2]:
        if not isinstance(item, dict):
            continue
        name, value = item.get('name'), item.get('value')
        if not isinstance(name, str) or not NAME.fullmatch(name) or name.casefold() in seen:
            continue
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            continue
        text = str(value).strip()[:MAX_VALUE_CHARS]
        if not text:
            continue
        entry = {'name': name, 'value': text}
        if item.get('masked') is True:
            digest = item.get('hash')
            if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                continue  # a masked value is only searchable (and shown) through its digest
            entry.update(masked=True, hash=digest, value=text[-5:])
        elif item.get('truncated') is True:
            entry['truncated'] = True
        seen.add(name.casefold())
        fields.append(entry)
        if len(fields) >= MAX_FIELDS:
            break
    return fields


def tracked(entry) -> dict | None:
    """The ``tracked`` event for a job lifecycle log entry that carries tracked fields."""
    if not isinstance(entry, dict) or entry.get('kind') not in ('lifecycle', 'tracked'):
        return None
    fields = clean_fields(entry.get('trackedFields') if entry.get('kind') == 'lifecycle' else entry.get('fields'))
    correlation = str(entry.get('correlationId') or entry.get('runId') or '')[:250]
    time = _time(entry.get('time'))
    if not fields or not correlation or time is None:
        return None
    failed = entry.get('failed') is True if entry.get('kind') == 'tracked' else entry.get('level') == 'ERROR'
    return {'kind': 'tracked', 'time': time, 'taskId': str(entry.get('taskId') or '')[:250],
            'correlationId': correlation, 'failed': failed, 'fields': fields}
