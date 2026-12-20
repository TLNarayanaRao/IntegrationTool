"""Starting Debug again replaces the project's earlier, abandoned debug session."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from app import store
from app.main import app, debugger


PROJECT = {
    'id': 'debug-replace', 'name': 'Debug Replace', 'active_task_id': 'worker',
    'tasks': [{'id': 'worker', 'name': 'Worker', 'kind': 'subtask', 'activities': [
        {'id': 'begin', 'name': 'Start', 'type': 'start', 'config': {}},
        {'id': 'done', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {'ok': 'true'}}},
    ], 'transitions': [{'id': 'next', 'source': 'begin', 'target': 'done'}]}],
    'properties': {'local': []},
}


class DebugSessionReplacementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(TemporaryDirectory())
        directory = Path(folder)
        self.enterContext(patch.multiple(store, DATA_DIR=directory, PROJECTS_DIR=directory / 'projects',
                                         LEGACY_DB=directory / 'mina.db'))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch('app.main._write_runtime_logs'))
        self.enterContext(patch('app.main._persist_debug_logs'))
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 52000))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8787'))
        saved = await self.client.put('/api/projects/debug-replace', json=PROJECT)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.started = []

    async def asyncTearDown(self):
        for session_id in self.started:
            if session_id in debugger.sessions:
                await self.client.post(f'/api/debug/{session_id}/action', json={'action': 'stop'})

    async def start(self):
        response = await self.client.post('/api/projects/debug-replace/debug',
                                          json={'task_id': 'worker', 'pause_at_entry': True})
        self.assertEqual(response.status_code, 200, response.text)
        session_id = response.json()['sessionId']
        self.started.append(session_id)
        return session_id

    def live(self):
        return [key for key, state in debugger.sessions.items()
                if state['project'].id == 'debug-replace' and state.get('status') not in ('completed', 'failed', 'stopped')]

    async def test_a_new_debug_start_stops_the_earlier_paused_session(self):
        first = await self.start()
        self.assertEqual(debugger.sessions[first]['status'], 'paused')
        second = await self.start()
        self.assertNotEqual(first, second)
        self.assertEqual(self.live(), [second])
        if first in debugger.sessions:
            self.assertIn(debugger.sessions[first]['status'], ('stopped', 'stopping'))

    async def test_five_restarts_leave_one_live_session(self):
        for _ in range(5):
            last = await self.start()
        self.assertEqual(self.live(), [last])


if __name__ == '__main__':
    unittest.main()
