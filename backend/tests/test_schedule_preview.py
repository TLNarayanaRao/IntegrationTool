import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone

import httpx

from app.main import app
from app.debugger import DebugManager
from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime


class SchedulePreviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://studio.test')
        self.addAsyncCleanup(self.client.aclose)

    async def preview(self, expression, after='2026-12-09T09:00:00Z', count=3):
        return await self.client.post('/api/schedule-preview', json={
            'expression': expression, 'after': after, 'count': count,
        })

    async def test_preview_matches_timer_for_ranges_steps_and_weekdays(self):
        start = datetime(2026, 12, 11, 16, 40, 56, tzinfo=timezone.utc)
        expression = '0,15-45/15 9-16 * * 1-5'
        response = await self.preview(expression, start.isoformat(), 5)
        self.assertEqual(response.status_code, 200, response.text)
        expected = []
        for _ in range(5):
            start = WorkflowRuntime._next_cron_time(expression, start)
            expected.append(start.isoformat().replace('+00:00', 'Z'))
        self.assertEqual(response.json()['occurrences'], expected)
        self.assertTrue(response.json()['complete'])

    async def test_offset_start_uses_utc_and_matches_both_day_fields(self):
        response = await self.preview('0 9 13 * 0', '2026-12-13T02:00:00-07:00', 1)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result['engineTimeZone'], 'UTC')
        self.assertEqual(result['occurrences'], ['2027-06-13T09:00:00Z'])

    async def test_impossible_or_sparse_schedule_stops_at_search_limit(self):
        impossible = (await self.preview('0 0 31 2 *')).json()
        self.assertEqual(impossible['occurrences'], [])
        self.assertFalse(impossible['complete'])
        sparse = (await self.preview('0 0 29 2 *', '2027-12-31T00:00:00Z')).json()
        self.assertEqual(sparse['occurrences'][:2], ['2028-02-29T00:00:00Z', '2032-02-29T00:00:00Z'])
        self.assertTrue(sparse['complete'])  # all three requested occurrences were found
        # 2100 is not a leap year: the next one is eight years away.
        self.assertEqual((await self.preview('0 0 29 2 *', '2097-01-01T00:00:00Z', 1)).json()['occurrences'], ['2104-02-29T00:00:00Z'])

    async def test_invalid_tokens_naive_dates_and_request_bounds_are_reported(self):
        for expression in ('0 9 * *', '*,60 9 * * *', '*/0 9 * * *', '0 9 * * Mon'):
            with self.subTest(expression=expression):
                self.assertEqual((await self.preview(expression)).status_code, 400)
        self.assertEqual((await self.preview('0 9 * * *', '2026-12-09T09:00:00')).status_code, 400)
        self.assertEqual((await self.preview('0 9 * * *', count=26)).status_code, 422)

    async def test_timer_reports_invalid_fields_even_when_other_fields_match(self):
        from app.faults import MinaFault

        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for expression in ('*,60 0 * * *', '0 0 * *,13 *', '*/0 9 * * *'):
            with self.subTest(expression=expression):
                with self.assertRaises(MinaFault) as failure:
                    WorkflowRuntime._next_cron_time(expression, start)
                self.assertEqual(failure.exception.fault_type, 'SCHEDULER')
                self.assertEqual((await self.preview(expression, start.isoformat())).status_code, 400)
        self.assertEqual(WorkflowRuntime._next_cron_time('0 0 31 12 *', start),
                         datetime(2026, 12, 31, tzinfo=timezone.utc))

    async def test_invalid_timer_routes_scheduler_fault_in_run_debug_and_archives(self):
        project = Project.model_validate({'id': 'timer-test', 'name': 'Timer test', 'tasks': [{
            'id': 'main', 'name': 'Main', 'kind': 'subtask', 'activities': [
                {'id': 'start', 'name': 'Start', 'type': 'start'},
                {'id': 'timer', 'name': 'Timer', 'type': 'timer', 'config': {
                    'runOnceOnLocalStart': False, 'scheduleMode': 'cron', 'cronExpression': '*,60 0 * * *'}},
                {'id': 'fault', 'name': 'Fault', 'type': 'end'}],
            'transitions': [{'id': 'a', 'source': 'start', 'target': 'timer'},
                            {'id': 'b', 'source': 'timer', 'target': 'fault', 'type': 'error'}],
        }]})

        runtime = WorkflowRuntime()
        result = await asyncio.wait_for(runtime.run(project.tasks[0], {}, project=project), timeout=5)
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['type'], 'SCHEDULER')

        manager = DebugManager(runtime)
        session = manager.start(project, 'main', {}, {}, {}, [], pause_on_error=False)['sessionId']
        try:
            state = await asyncio.wait_for(manager.action(session, 'resume'), timeout=5)
            self.assertEqual(state['status'], 'completed', state.get('logs'))
            self.assertEqual(state['output']['type'], 'SCHEDULER')
        finally:
            await manager.stop(session)

        command = ('import asyncio,json,sys;sys.path.insert(0,sys.argv[1]);'
                   'from application.main import run_task;'
                   'print(json.dumps(asyncio.run(run_task("main",{}))))')
        with tempfile.TemporaryDirectory() as directory:
            build = engine_python_files
            with self.subTest(archive=build.__name__):
                archive = Path(directory) / f'{build.__name__}.pyifpkg'
                with zipfile.ZipFile(archive, 'w') as package:
                    for name, body in build(project.model_dump(), {'local': []}).items():
                        package.writestr(name, body)
                child = await asyncio.to_thread(subprocess.run, [sys.executable, '-c', command, str(archive)],
                                                cwd=directory, capture_output=True, text=True, timeout=30)
                self.assertEqual(child.returncode, 0, child.stderr)
                self.assertEqual(json.loads(child.stdout)['type'], 'SCHEDULER')
