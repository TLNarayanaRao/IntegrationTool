"""Starter classification, event handoff and scheduling shared by execution modes."""

from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import logging
import re


CRON_SEARCH_DAYS = 8 * 366  # 29 February can be eight years away (1896 to 1904, 2096 to 2104)
CRON_FIELDS = (
    ('Minute', 0, 59), ('Hour', 0, 23), ('Day of month', 1, 31),
    ('Month', 1, 12), ('Day of week', 0, 6),
)
CRON_ITEM = re.compile(r'(?:\*|[0-9]+(?:-[0-9]+)?)(?:/[0-9]+)?')


class CronScheduleError(ValueError):
    fault_type = 'SCHEDULER'


@lru_cache(maxsize=128)
def compile_cron(fields):
    if len(fields) != len(CRON_FIELDS):
        raise CronScheduleError('Enter five cron fields: minute, hour, day of month, month, and day of week.')
    allowed = []
    for field, (label, low, high) in zip(fields, CRON_FIELDS):
        values = set()
        for item in field.split(','):
            if not CRON_ITEM.fullmatch(item):
                raise CronScheduleError(f'{label}: use numbers, ranges, lists, wildcards, or steps.')
            base, _, raw_step = item.partition('/')
            step = int(raw_step or 1)
            if step < 1:
                raise CronScheduleError(f'{label}: Cron step must be greater than zero.')
            start, end = low, high
            if base != '*':
                first, _, last = base.partition('-')
                start, end = int(first), int(last or first)
            if not low <= start <= end <= high:
                raise CronScheduleError(f'{label}: Cron value {item!r} is outside {low}-{high}.')
            values.update(range(start, end + 1, step))
        allowed.append(values)
    minutes, hours, month_days, months, week_days = allowed
    return (tuple(sorted(hour * 60 + minute for hour in hours for minute in minutes)),
            frozenset(month_days), frozenset(months), frozenset(week_days))


def schedule_zone(name):
    """The time zone a Timer was given by name. None: UTC, or the computer's own zone for a date and time."""
    text = str(name or '').strip()
    if text.lower() in ('', 'local', 'utc', 'z'):
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(text)
    except (ImportError, KeyError, ValueError, OSError):
        raise CronScheduleError(f'Unknown time zone {text[:60]!r}. Use UTC or a name such as Europe/Berlin.') from None


@lru_cache(maxsize=64)
def _day_instants(minutes, day, zone):
    """The UTC times of one local day, sorted.

    A time the clock skips in spring runs as much later as the clock moved. A
    time that occurs twice in autumn runs the first time only, except in a
    schedule for every hour: that one keeps its rhythm in real time.
    """
    every_hour = len({minute // 60 for minute in minutes}) == 24
    result = set()
    for minute in minutes:
        for fold in ((0, 1) if every_hour else (0,)):
            wall = day + timedelta(minutes=minute)
            instant = wall.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
            if every_hour and instant.astimezone(zone).replace(tzinfo=None) != wall:
                continue
            result.add(instant)
    return tuple(sorted(result))


def _next_zone_fire(schedule, after, zone):
    minutes, month_days, months, week_days = schedule
    cursor = after.astimezone(timezone.utc).replace(second=0, microsecond=0)
    limit = cursor + timedelta(days=CRON_SEARCH_DAYS)
    # One day earlier: a clock change at midnight can bring the previous day back.
    day = cursor.astimezone(zone).replace(tzinfo=None, hour=0, minute=0, fold=0) - timedelta(days=1)
    for _ in range(CRON_SEARCH_DAYS + 3):
        if day.month in months and day.day in month_days and (day.weekday() + 1) % 7 in week_days:
            instants = _day_instants(minutes, day, zone)
            position = bisect_right(instants, cursor)
            if position < len(instants):
                return instants[position] if instants[position] <= limit else None
        day += timedelta(days=1)
    return None


def next_cron_fire(schedule, after, zone=None):
    if zone is not None:
        return _next_zone_fire(schedule, after, zone)
    minutes, month_days, months, week_days = schedule
    cursor = after.astimezone(timezone.utc) if after.utcoffset() is not None else after
    cursor = cursor.replace(second=0, microsecond=0)
    limit = cursor + timedelta(days=CRON_SEARCH_DAYS)
    day = cursor.replace(hour=0, minute=0)
    after_minute = cursor.hour * 60 + cursor.minute
    while day <= limit:
        if day.month in months and day.day in month_days and (day.weekday() + 1) % 7 in week_days:
            position = bisect_right(minutes, after_minute)
            if position < len(minutes):
                fire = day + timedelta(minutes=minutes[position])
                return fire if fire <= limit else None
        day += timedelta(days=1)
        after_minute = -1
    return None


def next_cron_time(expression, after, zone=None):
    fire = next_cron_fire(compile_cron(tuple(expression.split())), after, schedule_zone(zone))
    if fire is None:
        raise CronScheduleError('Cron expression did not produce an execution time within eight years')
    return fire


CONTINUOUS_EVENT_OPERATIONS = {
    'basic': ('sqs_receive', 's3_event', 'cdc_receive', 'mllp_receive'),
    'timer': ('schedule',),
    'file': ('poll',),
    'ems': ('queue_receiver', 'topic_subscriber'),
    'jms': ('receive_message',),
    'amqp': ('receive',),
    'kafka': ('receive', 'get'),
    'pubsub': ('subscribe',),
    'sap': ('idoc_listener', 'rfc_bapi_listener'),
}
HTTP_EVENT_OPERATIONS = {'http_listener': ('listen',), 'rest': ('receiver',), 'soap': ('service',)}


def starter_mode(kind, operation):
    if kind == 'http_listener' or operation in HTTP_EVENT_OPERATIONS.get(kind, ()):
        return 'http'
    if operation in CONTINUOUS_EVENT_OPERATIONS.get(kind, ()):
        return 'schedule' if kind == 'timer' else 'listener'
    if kind in ('start', 'timer'):
        return 'once'
    return None


def graph_starters(activities, transitions, activity_id, is_start, is_external):
    incoming = set(transitions)
    roots = [item for item in activities if activity_id(item) not in incoming]
    external = [item for item in roots if not is_start(item) and is_external(item)]
    return external or [item for item in roots if is_start(item)]


def event_available(output):
    if not isinstance(output, dict):
        return output is not None
    if output.get('scheduledTime'):
        return True
    if 'received' in output:
        return bool(output['received'])
    if 'count' in output:
        return int(output.get('count') or 0) > 0
    return bool(output.get('messages') or output.get('MessageID') or output.get('messageId') or output.get('body') is not None)


def timer_enabled(value):
    return value is True or str(value).strip().lower() in ('true', '1', 'yes', 'on')


def timer_repeat(config, output=None):
    """Return whether to continue and the delay after a timer job.

    ``output`` is the timer event of that job. A cron timer waits for its next
    time itself, except after the extra local run at the start, which does not
    wait: the delay then lasts until the next cron time.
    """
    if str(config.get('scheduleMode') or '').strip().lower() == 'cron':
        if isinstance(output, dict) and output.get('triggerMode') == 'local-run-once':
            now = datetime.now(timezone.utc)
            try:
                fire = next_cron_time(str(config.get('cronExpression') or ''), now + timedelta(seconds=2), config.get('timezone'))
            except CronScheduleError as error:
                logging.getLogger('mina.python').warning('The timer ran once and stops: %s', error)
                return False, 0.0
            return True, max(1.0, (fire - now).total_seconds() + 0.05)
        return True, 0.0
    if not timer_enabled(config.get('repeatEnabled')):
        return False, 0.0
    seconds = {'seconds': 1, 'minutes': 60, 'hours': 3600, 'days': 86400}
    interval = float(config.get('interval') or 1) * seconds.get(str(config.get('unit') or 'minutes').lower(), 60)
    return True, max(1.0, interval)


if __name__ == '__main__':
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description='Generate the Studio starter operation registry')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    registry = {'continuous': CONTINUOUS_EVENT_OPERATIONS, 'http': HTTP_EVENT_OPERATIONS}
    args.output.write_text(json.dumps(registry, indent=2) + '\n', encoding='utf-8')
