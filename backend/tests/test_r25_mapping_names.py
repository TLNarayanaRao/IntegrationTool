"""Mappings read and write fields whatever script, sign or emoji their names contain."""
import asyncio
import json
import unittest

from app.mapper import is_loop_focus_expression, mapping_collection_path
from app.models import Project
from app.runtime import WorkflowRuntime

NAMES = ['plain', 'größe', '名前', 'नाम', 'e\u0301', 'smile😀', 'thumb👍🏽', 'family👨\u200d👩\u200d👧', 'price€']
TEXT = 'Grüße € “x” 😀👨\u200d👩\u200d👧🇮🇳 नमस्ते 日本𠮷 e\u0301 \u200f\u2028end'
AT = {'x': 0, 'y': 0}


def run(mappings, value, properties):
    schema = json.dumps({'type': 'object', 'properties': properties})
    project = Project(id='p', name='p', resources=[], schemas=[], properties={}, tasks=[{
        'id': 't', 'name': 't', 'kind': 'subtask',
        'activities': [
            {'id': 'Start', 'name': 'Start', 'type': 'start', 'position': AT, 'config': {}},
            {'id': 'M', 'name': 'M', 'type': 'mapper', 'position': AT, 'config': {'targetSchemaText': schema, 'mappings': mappings}},
            {'id': 'End', 'name': 'End', 'type': 'end', 'position': AT, 'config': {}}],
        'transitions': [{'id': 'a', 'source': 'Start', 'target': 'M'}, {'id': 'b', 'source': 'M', 'target': 'End'}]}])
    result = asyncio.run(WorkflowRuntime().run(project.tasks[0], value, {}, {}, project=project))
    if result.status != 'completed':
        raise AssertionError([entry['message'] for entry in result.logs if entry['level'] == 'ERROR'])
    return result.output


class MappingNameTests(unittest.TestCase):
    def test_a_field_is_read_directly_and_in_a_function(self):
        for name in NAMES:
            with self.subTest(name=ascii(name)):
                value = {name: TEXT}
                for expression, expected in (('${Start.' + name + '}', TEXT), ('concat(${Start.' + name + '}, "😀")', TEXT + '😀')):
                    self.assertEqual(expected, run([{'target': 'out', 'source': expression}], value, {'out': {'type': 'string'}})['out'])

    def test_a_field_is_read_inside_a_loop(self):
        for name in NAMES:
            with self.subTest(name=ascii(name)):
                item = {'type': 'object', 'properties': {name: {'type': 'string'}}}
                loop = {'target': 'out', 'operator': 'for-each', 'select': '${Start.rows}', 'source': '${Start.rows}'}
                rows = {'rows': [{name: TEXT}, {name: 'b'}]}
                for expression, expected in (('./' + name, [TEXT, 'b']), ('concat(./' + name + ', "!")', [TEXT + '!', 'b!'])):
                    output = run([loop, {'target': 'out.' + name, 'source': expression}], rows, {'out': {'type': 'array', 'items': item}})
                    self.assertEqual([{name: value} for value in expected], output['out'])

    def test_a_position_is_read_from_a_list(self):
        for name in NAMES:
            with self.subTest(name=ascii(name)):
                output = run([{'target': 'out', 'source': '${Start.rows[1].' + name + '}'}], {'rows': [{name: TEXT}]}, {'out': {'type': 'string'}})
                self.assertEqual(TEXT, output['out'])

    def test_paths_are_recognised_and_other_text_is_not(self):
        for name in NAMES:
            self.assertTrue(is_loop_focus_expression('./' + name), ascii(name))
            self.assertTrue(is_loop_focus_expression('../' + name + '[1]/' + name), ascii(name))
            self.assertEqual('a.' + name, mapping_collection_path('a.' + name, allow_bare=True))
        for text in ('./a b', './a+b', './a = b', './a(b)', 'a', ''):
            self.assertFalse(is_loop_focus_expression(text), text)


if __name__ == '__main__':
    unittest.main()
