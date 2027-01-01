"""A condition written with another language's operators is reported, and every failure names its setting."""
import json
import pathlib
import unittest

from app.debugger import DebugManager
from app.mapper import condition_mistake, execute
from app.models import Project
from app.runtime import WorkflowRuntime

CASES = json.loads(pathlib.Path(__file__).with_name('condition_mistakes.json').read_text(encoding='utf-8'))
DATA = {'s': 'OPEN', 'n': 5, 'b': True, 'z': None, 'list': [1], 'text': 'a && b'}


def project(transition=None, group=None):
    return Project.model_validate({'id': 'p', 'name': 'P', 'active_task_id': 'main', 'resources': [], 'properties': {'local': []}, 'tasks': [{
        'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
            {'id': 'start', 'type': 'start', 'name': 'Start'},
            {'id': 'step', 'type': 'log', 'name': 'Write Order', 'config': {'message': 'hi'}},
            {'id': 'end', 'type': 'end', 'name': 'End'}],
        'transitions': [{'id': 'a', 'source': 'start', 'target': 'step', **(transition or {})}, {'id': 'b', 'source': 'step', 'target': 'end'}],
        'groups': [{'id': 'g', 'name': 'Orders Loop', 'member_activity_ids': ['step'], **group}] if group else []}]})


class Syntax(unittest.TestCase):
    def test_mistakes(self):
        for text, hint in CASES['mistakes'].items():
            with self.subTest(text):
                self.assertEqual(condition_mistake(text), hint)
                with self.assertRaisesRegex(ValueError, 'is not valid: '):
                    WorkflowRuntime().condition(text, {'input': DATA, 'last': DATA, 'vars': {}, 'properties': {}, 'activities': {}})

    def test_correct_conditions_are_not_reported(self):
        for text in CASES['correct']:
            with self.subTest(text):
                self.assertEqual(condition_mistake(text), '')

    def test_datacompose_rule(self):
        rules = [{'target': 'a', 'operator': 'if', 'condition': '${input.s} === "OPEN"', 'source': '${input.n}'}]
        with self.assertRaisesRegex(ValueError, 'a.*use = instead of ==='):
            execute({'input': DATA}, rules, {})


class Places(unittest.IsolatedAsyncioTestCase):
    async def check(self, text, **parts):
        item = project(**parts)
        result = await WorkflowRuntime().run(item.tasks[0], DATA, {}, {}, project=item)
        manager = DebugManager(WorkflowRuntime())
        view = manager.start(item, 'main', DATA, {}, {}, [], 'local')
        while view['status'] not in ('completed', 'failed', 'stopped'):
            view = await manager.action(view['sessionId'], 'continue')
        for status, logs in ((result.status, result.logs), (view['status'], view['logs'])):
            self.assertEqual(status, 'failed')
            self.assertTrue(any(text in entry['message'] for entry in logs), [entry['message'] for entry in logs])

    async def test_transition(self):
        await self.check('condition to Write Order: The condition ${input.s} === "OPEN" is not valid: use = instead of ===',
                         transition={'type': 'success_condition', 'condition': '${input.s} === "OPEN"'})

    async def test_while_condition(self):
        await self.check('Orders Loop condition: ', group={'type': 'while', 'config': {'condition': 'number(${input.s}) > 1'}})

    async def test_repeat_condition(self):
        await self.check('Orders Loop condition: ', group={'type': 'repeat', 'config': {'condition': '${input.n} eq 5'}})

    async def test_collection(self):
        for kind in ('for_each', 'parallel_for_each'):
            await self.check("Orders Loop collection: number: expected a number, received text 'OPEN'",
                             group={'type': kind, 'config': {'collection': 'number(${input.s})'}})

    async def test_count(self):
        await self.check('Orders Loop count: ', group={'type': 'repeat', 'config': {'count': 'number(${input.s})'}})


if __name__ == '__main__':
    unittest.main()
