"""Timer schedules in a named time zone, also over daylight saving changes."""
import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx

from app import flow_intake
from app.faults import MinaFault
from app.main import app
from app.models import Activity
from app.runtime import WorkflowRuntime

BERLIN = 'Europe/Berlin'


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


def fires(expression, after, zone, count):
    result = []
    for _ in range(count):
        after = flow_intake.next_cron_time(expression, after, zone)
        result.append(after)
    return result


class ZoneScheduleTests(unittest.TestCase):
    def test_nine_o_clock_stays_nine_o_clock_over_both_clock_changes(self):
        # 2026: clocks move on 29 March and 25 October.
        self.assertEqual(fires('0 9 * * *', utc(2026, 3, 27, 12), BERLIN, 3), [utc(2026, 3, 28, 8), utc(2026, 3, 29, 7), utc(2026, 3, 30, 7)])
        self.assertEqual(fires('0 9 * * *', utc(2026, 10, 24, 1), BERLIN, 2), [utc(2026, 10, 24, 7), utc(2026, 10, 25, 8)])

    def test_a_skipped_time_runs_later_and_a_repeated_time_runs_once(self):
        self.assertEqual(fires('30 2 * * *', utc(2026, 3, 28, 12), BERLIN, 2), [utc(2026, 3, 29, 1, 30), utc(2026, 3, 30, 0, 30)])
        self.assertEqual(fires('30 2 * * *', utc(2026, 10, 24, 12), BERLIN, 2), [utc(2026, 10, 25, 0, 30), utc(2026, 10, 26, 1, 30)])

    def test_a_schedule_for_every_hour_keeps_its_rhythm(self):
        for start in (utc(2026, 3, 28, 22), utc(2026, 10, 24, 22)):
            times = [start, *fires('*/15 * * * *', start, BERLIN, 40)]
            self.assertEqual({(b - a).total_seconds() for a, b in zip(times, times[1:])}, {900.0})

    def test_the_weekday_is_the_local_one(self):
        # Monday 01:00 in Kolkata is still Sunday in UTC.
        self.assertEqual(fires('0 1 * * 1', utc(2026, 12, 9), 'Asia/Kolkata', 1), [utc(2026, 12, 13, 19, 30)])

    def test_a_clock_change_at_midnight_loses_no_run(self):
        for zone in ('Africa/Cairo', 'America/Havana', 'Asia/Beirut', 'Australia/Lord_Howe'):
            with self.subTest(zone=zone):
                times = fires('30 0 * * *', utc(2025, 12, 31, 23), zone, 366)
                days = [item.astimezone(ZoneInfo(zone)).date() for item in times]
                self.assertEqual(len(set(days)), 366)
                self.assertEqual(times, sorted(set(times)))

    def test_local_and_utc_keep_the_schedule_of_existing_projects(self):
        for zone in (None, '', 'local', 'UTC', 'utc'):
            self.assertEqual(fires('0 9 * * *', utc(2026, 7, 1), zone, 1), [utc(2026, 7, 1, 9)])

    def test_an_unknown_zone_is_named(self):
        for zone in ('Mars/Base', '../secret', 'Europe', 'x' * 400):
            with self.subTest(zone=zone[:20]), self.assertRaisesRegex(flow_intake.CronScheduleError, 'Unknown time zone'):
                flow_intake.next_cron_time('0 9 * * *', utc(2026, 1, 1), zone)

    def test_a_date_that_never_comes_still_ends(self):
        with self.assertRaisesRegex(flow_intake.CronScheduleError, 'eight years'):
            flow_intake.next_cron_time('0 0 30 2 *', utc(2026, 1, 1), BERLIN)


class TimerActivityTests(unittest.IsolatedAsyncioTestCase):
    async def timer(self, **config):
        waits = []

        class Clock(datetime):  # the wait checks the clock again: it is past every scheduled time afterwards
            @classmethod
            def now(cls, zone=None):
                return datetime(2101, 1, 1, tzinfo=timezone.utc) if waits else datetime.now(zone)

        async def sleep(seconds, *_):
            waits.append(seconds)
        runtime = WorkflowRuntime()
        activity = Activity(id='t', name='Nightly', type='timer', config={'operation': 'schedule', 'runOnceOnLocalStart': False, **config})
        ctx = {'logs': [], 'input': {}, 'last': {}, 'vars': {}, 'activities': {}, 'context': {'environment': 'prod'}, '_resolvedActivityInputs': {}}
        with patch('app.runtime.asyncio.sleep', sleep), patch('app.runtime.datetime', Clock):
            return await runtime._execute_activity(activity, ctx)

    async def test_the_engine_uses_the_zone_for_cron_and_for_a_date(self):
        output = await self.timer(scheduleMode='cron', cronExpression='0 9 * * *', timezone='Asia/Kolkata')
        self.assertIn('T03:30:00+00:00', output['scheduledTime'])
        output = await self.timer(scheduleMode='dateTime', scheduledDateTime='2099-07-01T09:00', timezone=BERLIN)
        self.assertEqual(output['scheduledTime'], '2099-07-01T07:00:00+00:00')

    async def test_a_wrong_zone_is_a_schedule_error(self):
        for config in ({'scheduleMode': 'cron', 'cronExpression': '0 9 * * *'}, {'scheduledDateTime': '2099-07-01T09:00'}):
            with self.assertRaises(MinaFault) as failure:
                await self.timer(timezone='Mars/Base', **config)
            self.assertEqual(failure.exception.fault_type, 'SCHEDULER')
            self.assertIn('Mars/Base', str(failure.exception))

    async def test_the_preview_uses_the_same_rules(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://studio.test') as client:
            answer = await client.post('/api/schedule-preview', json={'expression': '30 2 * * *', 'after': '2026-03-28T12:00:00Z', 'count': 2, 'timezone': BERLIN})
            self.assertEqual(answer.json()['occurrences'], ['2026-03-29T01:30:00Z', '2026-03-30T00:30:00Z'])
            self.assertEqual(answer.json()['engineTimeZone'], BERLIN)
            wrong = await client.post('/api/schedule-preview', json={'expression': '30 2 * * *', 'timezone': 'Mars/Base'})
            self.assertEqual(wrong.status_code, 400)
