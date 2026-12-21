"""Mapping assistant (R13): the expressions and rules the guided builders produce
(frontend/src/mappingAssistBuilders.ts, frozen in frontend/tests/r13-mapper-assist-cases.json)
run unchanged in Map & Test, activity Input mappings, the Studio runtime/debugger and the
exported Python engine."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from tests import test_python_mapper_parity as parity  # module import: do not re-run its tests here

CASES = Path(__file__).resolve().parents[2] / 'frontend' / 'tests' / 'r13-mapper-assist-cases.json'


def fixture():
    return json.loads(CASES.read_text(encoding='utf-8'))


def rules(data):
    output = []
    for case in data['cases']:
        rule = {key: value for key, value in case['rule'].items() if key != '$rule'}
        output.append({'target': case['target'], 'functions': [], 'enabled': True, **rule})
    return output + [dict(child, functions=[], enabled=True) for child in data['children']]


class MappingAssistEngineTests(unittest.TestCase):
    maxDiff = None
    project = parity.PythonMapperParityTests.project
    assert_studio = parity.PythonMapperParityTests.assert_studio

    def test_fixture_covers_every_guided_operator_and_builder(self):
        data = fixture()
        operators = {part['operator'] for case in data['cases'] if case['build']['kind'] == 'choose'
                     for branch in case['build']['branches'] for part in branch['condition']['parts']}
        self.assertEqual(operators, {'equals', 'notEquals', 'greater', 'greaterOrEqual', 'less', 'lessOrEqual', 'empty',
                                     'notEmpty', 'contains', 'startsWith', 'endsWith', 'oneOf', 'matches'})
        self.assertEqual({case['build']['kind'] for case in data['cases']}, {'if', 'choose', 'function', 'loop'})

    def test_guided_rules_pass_mapping_validation(self):
        from app.mapper import validate_mapping_rules
        errors = validate_mapping_rules(rules(fixture()), {})
        self.assertEqual(errors, [])

    def test_map_and_test_runs_the_generated_expressions(self):
        from app.main import mapper_test
        data = fixture()
        preview = mapper_test({'input': data['sample'], 'mappings': rules(data)})
        self.assertEqual(preview['output'], data['expected'])
        self.assertNotIn('skipped', preview['output'])
        self.assertNotIn('none', preview['output'])

    def test_json_sample_preview_matches(self):
        # The assistant's "Test with sample data" button posts the DataCompose JSON sample text.
        from app.main import mapper_test
        data = fixture()
        preview = mapper_test({'inputJson': json.dumps(data['sample']), 'mappings': rules(data)})
        self.assertEqual(preview['output'], data['expected'])

    def test_loop_preview_lists_group_keys_and_positions(self):
        # previewRule() in mappingAssistBuilders.ts adds these item expressions to child-free loop previews.
        from app.main import mapper_test
        data = fixture()
        preview = mapper_test({'input': data['sample'], 'mappings': [
            {'target': 'groups', 'targetType': 'object[]', 'functions': [], 'enabled': True, 'operator': 'for-each-group',
             'source': '${order.lines}', 'select': '${order.lines}', 'groupBy': './cat', 'itemExpression': 'current-grouping-key()'},
            {'target': 'items', 'targetType': 'object[]', 'functions': [], 'enabled': True, 'operator': 'for-each',
             'source': '${order.lines}', 'select': '${order.lines}', 'itemExpression': 'position()'},
        ]})
        self.assertEqual(preview['output'], {'groups': ['x', 'y'], 'items': [1, 2, 3]})

    def test_activity_input_mappings_match(self):
        from app.runtime import WorkflowRuntime
        data = fixture()
        inputs = {}
        for rule in rules(data):
            operator = rule.get('operator')
            extra = {key: value for key, value in rule.items() if key not in ('target', 'operator', 'functions', 'enabled')}
            inputs[rule['target']] = {'$rule': operator, **extra} if operator else rule['source']
        context = {'input': json.loads(json.dumps(data['sample'])), 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}
        self.assertEqual(WorkflowRuntime().map_input_values(inputs, context), data['expected'])

    def test_runtime_debug_and_exported_engine_match(self):
        from app.raw_python import engine_python_files
        data = fixture()
        project = self.project(rules(data), {'result': '${last}'})
        self.assert_studio(project, data['sample'], data['expected'])
        files = engine_python_files(project, {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            run = parity.run_archive([sys.executable, '-m', 'application.main'], directory, data['sample'])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), data['expected'])


if __name__ == '__main__':
    unittest.main()
