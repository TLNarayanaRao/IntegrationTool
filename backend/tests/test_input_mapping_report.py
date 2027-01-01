"""An activity whose Input mappings fail names every field, not only the first problem."""
import unittest

from app.debugger import DebugManager
from app.models import Project
from app.runtime import WorkflowRuntime

DATA = {'x': 'q', 'y': 'r', 'rows': [{'n': 'x', 'k': 1}, {'n': 2, 'k': 1}, {'n': 'z', 'k': 1}]}


class InputMappings(unittest.TestCase):
    def map(self, mappings, data=DATA):
        return WorkflowRuntime().map_input_values(mappings, {'input': data, 'last': data, 'vars': {}, 'properties': {}, 'activities': {}})

    def fault(self, mappings):
        with self.assertRaises(Exception) as caught:
            self.map(mappings)
        return caught.exception

    def test_one_field_is_named_and_keeps_its_type(self):
        fault = self.fault({'ok': '${input.x}', 'level': 'number(${input.x})'})
        self.assertIs(type(fault), RuntimeError)
        self.assertEqual(str(fault), "level: number: expected a number, received text 'q'")

    def test_every_field(self):
        fault = self.fault({'headers.a': 'number(${input.x})', 'ok': '${input.x}', 'body': 'number(${input.y})'})
        self.assertEqual(str(fault), "Input mapping failed: 2 errors\n1. headers.a: number: expected a number, received text 'q'\n"
                                     "2. body: number: expected a number, received text 'r'")
        self.assertEqual((fault.fault_type, fault.details['errorCount']), ('RuntimeError', 2))

    def test_loop_positions(self):
        fault = self.fault({'lines': {'$rule': 'for-each', 'source': '${input.rows}'}, 'lines.qty': 'number(${input.rows.n})', 'lines.key': '${input.rows.k}'})
        self.assertEqual([error.split(':')[0] for error in fault.errors], ['lines[1].qty', 'lines[3].qty'])

    def test_good_mappings_are_unchanged(self):
        self.assertEqual(self.map({'a.b': '${input.x}', 'lines': {'$rule': 'for-each', 'source': '${input.rows}'}, 'lines.key': '${input.rows.k}'}),
                         {'a': {'b': 'q'}, 'lines': [{'key': 1}] * 3})

    def test_the_report_is_bounded(self):
        data = {'rows': [{'n': 'x'}] * 3000}
        with self.assertRaises(ValueError) as caught:
            self.map({'lines': {'$rule': 'for-each', 'source': '${input.rows}'}, 'lines.qty': 'number(${input.rows.n})'}, data)
        self.assertEqual(len(caught.exception.errors), 1000)


class RunAndDebug(unittest.IsolatedAsyncioTestCase):
    async def test_the_same_report(self):
        item = Project.model_validate({'id': 'p', 'name': 'P', 'active_task_id': 'main', 'resources': [], 'properties': {'local': []}, 'tasks': [{
            'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
                {'id': 'start', 'type': 'start', 'name': 'Start'},
                {'id': 'step', 'type': 'log', 'name': 'Step', 'config': {'inputMappings': {'message': 'number(${input.x})', 'level': 'number(${input.y})'}}},
                {'id': 'end', 'type': 'end', 'name': 'End'}],
            'transitions': [{'id': 'a', 'source': 'start', 'target': 'step'}, {'id': 'b', 'source': 'step', 'target': 'end'}]}]})
        result = await WorkflowRuntime().run(item.tasks[0], DATA, {}, {}, project=item)
        manager = DebugManager(WorkflowRuntime())
        view = manager.start(item, 'main', DATA, {}, {}, [], 'local')
        while view['status'] not in ('completed', 'failed', 'stopped'):
            view = await manager.action(view['sessionId'], 'continue')
        for status, logs in ((result.status, result.logs), (view['status'], view['logs'])):
            self.assertEqual(status, 'failed')
            self.assertTrue(any('Input mapping failed: 2 errors\n1. message: ' in entry['message'] for entry in logs), logs)


if __name__ == '__main__':
    unittest.main()
