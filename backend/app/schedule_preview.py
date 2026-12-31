"""Preview the Timer's five-field cron schedule without starting a task."""

from datetime import datetime, timezone

from .flow_intake import CRON_SEARCH_DAYS, compile_cron, next_cron_fire, schedule_zone


def preview_cron(expression: str, after: datetime, count: int, zone_name: str | None = None) -> dict:
    if after.utcoffset() is None:
        raise ValueError("Preview start must include a UTC offset.")
    cursor = after.astimezone(timezone.utc).replace(second=0, microsecond=0)
    if not 2 <= cursor.year <= 9900:
        raise ValueError("Preview start must be between years 2 and 9900.")

    parts = tuple(expression.split())
    schedule, zone = compile_cron(parts), schedule_zone(zone_name)
    timestamps = []
    for _ in range(count):
        candidate = next_cron_fire(schedule, cursor, zone)
        if candidate is None:
            break
        timestamps.append(candidate.isoformat().replace('+00:00', 'Z'))
        cursor = candidate
    return {'expression': ' '.join(parts), 'engineTimeZone': str(zone or 'UTC'), 'occurrences': timestamps,
            'searchLimitDays': CRON_SEARCH_DAYS, 'complete': len(timestamps) == count}
