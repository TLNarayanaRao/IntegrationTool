"""Preview the Timer's five-field UTC cron schedule without starting a task."""

from datetime import datetime, timezone

from .flow_intake import CRON_SEARCH_DAYS, compile_cron, next_cron_fire


def preview_cron(expression: str, after: datetime, count: int) -> dict:
    if after.utcoffset() is None:
        raise ValueError("Preview start must include a UTC offset.")
    cursor = after.astimezone(timezone.utc).replace(second=0, microsecond=0)
    if not 2 <= cursor.year <= 9900:
        raise ValueError("Preview start must be between years 2 and 9900.")

    parts = tuple(expression.split())
    schedule = compile_cron(parts)
    timestamps = []
    for _ in range(count):
        candidate = next_cron_fire(schedule, cursor)
        if candidate is None:
            break
        timestamps.append(candidate.isoformat().replace('+00:00', 'Z'))
        cursor = candidate
    return {'expression': ' '.join(parts), 'engineTimeZone': 'UTC', 'occurrences': timestamps,
            'searchLimitDays': CRON_SEARCH_DAYS, 'complete': len(timestamps) == count}
