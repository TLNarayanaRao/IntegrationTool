"""Loops over large collections: cost per item stays level, and items stay isolated from each other."""
import asyncio
import marshal
import unittest
from unittest.mock import patch

from app import runtime as runtime_module
from app import yaml_documents
from app.models import Activity, GroupDefinition, Project, TaskDefinition, TaskVariable, Transition
from app.runtime import WorkflowRuntime


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier, config=config)


def flow(activities, group, variables=(), end=None):
    ids = ['start', *(item.id for item in activities), 'end']
    task = TaskDefinition(id='main', name='Main', kind='starter',
                          activities=[act('start', 'start'), *activities, act('end', 'end', **({'inputMappings': end} if end else {}))],
                          transitions=[Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])],
                          groups=[group], task_variables=list(variables))
    return Project(id='p', name='P', tasks=[task])


def run(project, payload):
    result = asyncio.run(WorkflowRuntime().run(project.tasks[0], payload, {}, {}, project=project))
    assert result.status == 'completed', [entry['message'] for entry in result.logs[-3:]]
    return result


def rows(count):
    return [{'id': index, 'text': 'x' * 50} for index in range(count)]


class LoopScaling(unittest.TestCase):
    def copied(self, project, count):
        """Bytes that the runtime copies while the task runs."""
        total, original = [0], runtime_module.snapshot_value

        def measure(value, memo=None):
            try:
                total[0] += len(marshal.dumps(value))
            except ValueError:
                pass
            return original(value, memo)
        with patch.object(runtime_module, 'snapshot_value', measure):
            run(project, {'rows': rows(count)})
        return total[0]

    def assert_level(self, project):
        small, large = self.copied(project, 40), self.copied(project, 400)
        self.assertLess(large, small * 20)  # ten times the rows; copying everything per row gives a hundred

    def test_parallel_for_each_copies_the_input_once(self):
        self.assert_level(flow([act('note', 'log', message='${vars.row.id}')], GroupDefinition(
            id='g', type='parallel_for_each', name='Rows', member_activity_ids=['note'],
            config={'source': '${input.rows}', 'currentElementName': 'row', 'maxConcurrency': 4})))

    def test_pass_through_steps_copy_the_payload_once(self):
        self.assert_level(flow([act('note', 'log', message='x'), act('join', 'basic', operation='empty')], GroupDefinition(
            id='g', type='for_each', name='Rows', member_activity_ids=['note', 'join'],
            config={'source': '${input.rows}', 'currentElementName': 'row'})))

    def test_a_pass_through_step_records_the_payload_of_that_moment(self):
        project = flow([act('first', 'log', message='x'),
                        act('change', 'basic', operation='assign', variable='doc', inputMappings={'value': '${input.rows}'}),
                        act('second', 'log', message='x')],
                       GroupDefinition(id='g', type='none', name='G', member_activity_ids=['first', 'change', 'second'], config={}),
                       [TaskVariable(name='doc', data_type='array', value=[])])
        outputs = run(project, {'rows': rows(2)}).activity_outputs
        self.assertEqual(outputs['first']['output'], {'rows': rows(2)})
        self.assertEqual(outputs['second']['output'], outputs['change']['output'])
        self.assertNotEqual(outputs['second']['output'], outputs['first']['output'])

    def test_parallel_items_keep_their_own_outputs_and_read_earlier_ones(self):
        project = flow([act('before', 'mapper', mappings=[{'target': 'base', 'constant': '7', 'targetType': 'string'}]),
                        act('work', 'mapper', mappings=[
                            {'target': 'id', 'source': '${vars.row.id}', 'targetType': 'number'},
                            {'target': 'base', 'source': '${activities.before.output.base}', 'targetType': 'string'},
                            {'target': 'count', 'source': 'count(${input.rows})', 'targetType': 'number'}]),
                        act('again', 'mapper', mappings=[
                            {'target': 'seen', 'source': '${activities.work.output.id}', 'targetType': 'number'},
                            {'target': 'base', 'source': '${work.base}', 'targetType': 'string'},
                            {'target': 'count', 'source': '${work.count}', 'targetType': 'number'}])],
                       GroupDefinition(id='g', type='parallel_for_each', name='Rows', member_activity_ids=['work', 'again'],
                                       config={'source': '${input.rows}', 'currentElementName': 'row', 'maxConcurrency': 8}))
        result = run(project, {'rows': rows(40)})
        self.assertEqual([(item['seen'], item['base'], item['count']) for item in result.output['result']],
                         [(index, '7', 40) for index in range(40)])
        # As before, what ran inside the items is not published on the job itself.
        self.assertIn('before', result.activity_outputs)
        self.assertNotIn('work', result.activity_outputs)

    def test_a_long_loop_is_bounded_by_its_iterations_not_by_its_steps(self):
        project = flow([act('a', 'log', message='x'), act('b', 'log', message='x')], GroupDefinition(
            id='g', type='for_each', name='Rows', member_activity_ids=['a', 'b'], config={'source': '${input.rows}', 'maxIterations': 1000}))
        with patch.object(WorkflowRuntime, 'STEP_LIMIT', 100):
            run(project, {'rows': [1] * 400})
        with self.assertRaises(AssertionError) as caught:
            run(project, {'rows': [1] * 1001})
        self.assertIn('maxIterations=1000', str(caught.exception))


class YamlAliases(unittest.TestCase):
    def parse(self, text, **config):
        return yaml_documents.parse({'yamlText': text, **config}, None)

    def fault(self, text, **config):
        with self.assertRaises(yaml_documents.YamlFault) as caught:
            self.parse(text, **config)
        return caught.exception

    def test_nested_aliases_cannot_exhaust_the_memory(self):
        lists = 'a0: &a0 [x,x,x,x,x,x,x,x,x,x]\n' + ''.join(
            f'a{level}: &a{level} [{",".join([f"*a{level - 1}"] * 10)}]\n' for level in range(1, 12))
        self.assertIn('aliases', str(self.fault(lists)))
        self.assertIn('aliases', str(self.fault(lists, yamlMultiDocument=True)))
        merges = 'a0: &a0 {x: 1}\n' + ''.join(
            f'a{level}: &a{level} {{<<: [{",".join([f"*a{level - 1}"] * 10)}]}}\n' for level in range(1, 12))
        try:  # PyYAML 6.0.5 keeps one copy of a repeated key, earlier versions keep all of them.
            self.assertEqual(self.parse(merges)['data']['a11'], {'x': 1})
        except yaml_documents.YamlFault as error:
            self.assertIn('aliases', str(error))

    def test_a_self_reference_or_very_deep_nesting_is_a_yaml_fault(self):
        for text in ('&a [*a]', 'a: &x {b: *x}', '[' * 60000 + ']' * 60000):
            self.assertIn('nested too deeply', str(self.fault(text)))

    def test_ordinary_aliases_dates_and_errors(self):
        self.assertEqual(self.parse('base: &b {x: 1, d: 2026-01-02}\nuse:\n  <<: *b\n  y: "é"\nagain: *b')['data'],
                         {'base': {'x': 1, 'd': '2026-01-02'}, 'use': {'x': 1, 'd': '2026-01-02', 'y': 'é'},
                          'again': {'x': 1, 'd': '2026-01-02'}})
        self.assertEqual(self.parse('---\na: 1\n---\n- 2', yamlMultiDocument=True)['data'], [{'a': 1}, [2]])
        self.assertIsNone(self.parse('# only a comment')['data'])
        self.assertEqual(self.fault('a: 1\nb: [1, 2').details, {'line': 2, 'column': 9})
        self.assertIn('constructor', str(self.fault('!!python/object/apply:os.system ["x"]')))


if __name__ == '__main__':
    unittest.main()
