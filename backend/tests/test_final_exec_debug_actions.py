"""Debugger step/tool actions that do not apply, or carry malformed arguments, fail clearly."""
from __future__ import annotations

import asyncio
import unittest

from app.debugger import DebugManager
from app.models import Activity, Project, TaskDefinition, Transition
from app.runtime import WorkflowRuntime


def project():
    steps = [Activity(id='start', type='start', name='Start'), Activity(id='end', type='end', name='End')]
    flow = TaskDefinition(id='t', name='t', kind='starter', activities=steps,
                          transitions=[Transition(id='a', source='start', target='end')])
    return Project(id='p', name='P', tasks=[flow])


INPUT = {'items': [{'z': 1}, 2], 'a': 's', 'o': {'k': 1}}


class SetValuePaths(unittest.TestCase):
    def set_value(self, path, value=9):
        async def scenario():
            manager = DebugManager(WorkflowRuntime())
            session = manager.start(project(), 't', INPUT, {}, {}, [], 'local')['sessionId']
            try:
                await manager.action(session, 'set_value', {'path': path, 'value': value})
            except ValueError as error:
                return error
            return manager.sessions[session]['frames'][-1]['context']['input']
        return asyncio.run(scenario())

    def test_array_index_paths_edit_the_element(self):
        self.assertEqual(self.set_value('input.items[0].z'), {**INPUT, 'items': [{'z': 9}, 2]})
        self.assertEqual(self.set_value('input.items[1]'), {**INPUT, 'items': [{'z': 1}, 9]})
        self.assertEqual(self.set_value('input.items[-1]'), {**INPUT, 'items': [{'z': 1}, 9]})
        self.assertEqual(self.set_value('input.items[2]'), {**INPUT, 'items': [{'z': 1}, 2, 9]})  # append
        self.assertEqual(self.set_value('input.o.k'), {**INPUT, 'o': {'k': 9}})
        self.assertEqual(self.set_value('input.new.deep'), {**INPUT, 'new': {'deep': 9}})

    def test_malformed_or_inapplicable_paths_are_rejected_without_changing_values(self):
        for path in ('input.', 'input.a..b', 'input.items[x]', 'input.items[5]', 'input.a.b', 'input.items[0',
                     'input.o[0]', 'input.items.k'):
            with self.subTest(path=path):
                outcome = self.set_value(path)
                self.assertIsInstance(outcome, ValueError, outcome)


class TestActivityTimeout(unittest.TestCase):
    def test_invalid_timeout_is_reported_without_leaking_an_unawaited_coroutine(self):
        import gc
        import warnings

        async def scenario():
            manager = DebugManager(WorkflowRuntime())
            session = manager.start(project(), 't', {}, {}, {}, [], 'local')['sessionId']
            return await manager.action(session, 'test_activity', {'activity_id': 'end', 'timeout_seconds': 'abc'})

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            view = asyncio.run(scenario())
            gc.collect()
        self.assertEqual(view['lastActivityTest']['status'], 'failed')
        self.assertFalse([item for item in caught if 'never awaited' in str(item.message)], [str(i.message) for i in caught])


if __name__ == '__main__':
    unittest.main()
