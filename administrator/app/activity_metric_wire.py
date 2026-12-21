"""Read bounded, complete batches of structured worker logs for timing collection."""
import json
import math
import os
from datetime import datetime, timezone

from .business_key_wire import tracked


CHUNK_BYTES = 256 * 1024
OVERSIZE_BYTES = 2 * 1024 * 1024
MAX_BATCHES_PER_LOG = 16


def timestamp(value):
    result = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('A timezone is required')
    return result.astimezone(timezone.utc).isoformat(timespec='microseconds')


def timing(entry):
    if not isinstance(entry, dict) or entry.get('kind') not in ('activity', 'event'):
        return None
    activity = entry.get('runtimeActivityId') or entry.get('activityId')
    duration = entry.get('durationMs')
    if (not isinstance(activity, str) or not activity or type(duration) not in (int, float)
            or not 0 <= duration < 1e12 or not math.isfinite(duration)):
        return None
    try:
        time = timestamp(entry.get('time'))
    except (ValueError, OverflowError):
        return None
    def label(value):
        return str(value or '')[:250]
    return {'kind': entry['kind'], 'time': time, 'activityId': label(activity),
            'activityName': label(entry.get('activityName') or activity), 'taskId': label(entry.get('taskId')),
            'activityType': label(entry.get('activityType')), 'operation': label(entry.get('operation')),
            'correlationId': label(entry.get('correlationId') or entry.get('runId')),
            'level': 'ERROR' if entry.get('level') == 'ERROR' else 'INFO', 'durationMs': duration}


def read_batch(path, instance, cursors):
    try:
        if path.is_symlink():
            return None
        with path.open('rb') as stream:
            info = os.fstat(stream.fileno())
            source = f'{instance}:{info.st_dev}:{info.st_ino}'
            offset = cursors.get(source, 0)
            if info.st_size < offset:
                # Copy/truncate rotation reuses the inode. Treat it as a new stream.
                source += f':{info.st_ctime_ns}'
                offset = cursors.get(source, 0)
            stream.seek(offset)
            data = stream.read(CHUNK_BYTES)
            boundary = data.rfind(b'\n')
            if boundary < 0 and len(data) == CHUNK_BYTES:
                data += stream.readline(OVERSIZE_BYTES)
                boundary = data.rfind(b'\n')
                if boundary < 0 and len(data) >= OVERSIZE_BYTES:
                    boundary = len(data) - 1
    except OSError:
        return None
    if boundary < 0:
        return None
    events = []
    for line in data[:boundary].split(b'\n'):
        # Native workers write JSON and Python archive loggers may prepend time/level.
        marker = line.find(b'{')
        if marker < 0 or b'"durationMs"' not in line:
            continue
        try:
            entry = json.loads(line[marker:])
            # Job lifecycle entries carry tracked fields (business keys), see business_key_wire.
            event = timing(entry) or tracked(entry)
        except (ValueError, RecursionError):
            continue
        if event:
            events.append(event)
    return {'source': source, 'instance': instance, 'start': offset, 'end': offset + boundary + 1, 'events': events}
