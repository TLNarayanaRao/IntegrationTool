"""Round 34: a failing broker message must not spin the Debug listener."""
import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

os.environ.setdefault('MINA_DATA_DIR', tempfile.mkdtemp())
from app import main
from app.debugger import DebugManager
from app.models import Project
from app.runtime import WorkflowRuntime


def project(failing):
    steps = [{'id': 'in', 'name': 'In', 'type': 'kafka', 'position': {'x': 1, 'y': 1}, 'config': {'operation': 'receive', 'topic': 'orders'}},
             {'id': 'step', 'name': 'Step', 'type': 'throw' if failing else 'log', 'position': {'x': 2, 'y': 1}, 'config': {'message': 'work'}},
             {'id': 'end', 'name': 'End', 'type': 'end', 'position': {'x': 3, 'y': 1}, 'config': {}}]
    edges = [{'id': 'a', 'source': 'in', 'target': 'step', 'type': 'success'}, {'id': 'b', 'source': 'step', 'target': 'end', 'type': 'success'}]
    return Project.model_validate({'id': 'r34-debug', 'name': 'R34', 'tasks': [
        {'id': 't', 'name': 'T', 'kind': 'starter', 'groups': [], 'activities': steps, 'transitions': edges}]})


class DebugListenerTests(unittest.IsolatedAsyncioTestCase):
    async def deliveries(self, failing, seconds=2.0):
        """How often the broker delivers while one message is always available."""
        runtime = WorkflowRuntime()
        debug = DebugManager(runtime)
        item = project(failing)
        task = item.tasks[0]
        count = 0
        execute = runtime.execute_with_policy

        async def receive(activity, context, *rest, **options):
            nonlocal count
            if activity.id != 'in':
                return await execute(activity, context, *rest, **options)
            count += 1
            await asyncio.sleep(0.005)
            return {'received': True, 'body': 'order', 'topic': 'orders', 'offset': 1}
        with (patch.object(main, 'runtime', runtime), patch.object(main, 'debugger', debug), patch.object(main, '_publish_runtime_state'),
              patch.object(main, 'append_project_logs'), patch.object(main, '_persist_debug_logs', new_callable=AsyncMock),
              patch.object(runtime, 'execute_with_policy', receive)):
            session = debug.start(item, 't', {}, {}, {}, [])['sessionId']
            debug.sessions[session]['pauseOnError'] = False
            loop = asyncio.create_task(main._continuous_event_loop(item, task, task.activities[0], 'local', session))
            await asyncio.sleep(seconds)
            state = debug.sessions[session]
            status = state['status']
            await debug.stop(session)
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
        return count, status, state

    async def test_a_message_that_always_fails_is_retried_slowly(self):
        count, status, state = await self.deliveries(True)
        self.assertEqual(status, 'listening')
        self.assertEqual(count, 2)  # at once, then after one second; the next one waits two

    async def test_messages_that_succeed_are_not_slowed_down(self):
        count, _, state = await self.deliveries(False, 1.5)
        self.assertGreater(count, 10)


if __name__ == '__main__':
    unittest.main()