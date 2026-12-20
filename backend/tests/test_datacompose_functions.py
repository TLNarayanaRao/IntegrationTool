"""DataCompose audit: every Studio catalog function exists in the engine and
fails with a clear mapping error, never a raw Python exception."""
import re
import unittest
from pathlib import Path

from app.main import mapper_test
from app.mapper import MappingExecutionLimit, apply_function, validate_mapping_rules

CATALOG = (Path(__file__).parents[2] / 'frontend' / 'src' / 'mapper-functions.ts').read_text(encoding='utf-8')
ENTRIES = re.findall(r'fn\("[^"]+",\s*"([^"]+)",\s*"([^"]+)"', CATALOG)
EDGE_VALUES = {'null': None, 'empty': '', 'unicode': 'Zoë 😀 注文', 'object': {'a': 1}, 'array': [1, 'x'],
               'huge': 'x' * 100000, 'boolean': True}


class CatalogTests(unittest.TestCase):
    def test_catalog_is_complete_and_known_to_validation(self):
        names = [name for name, _ in ENTRIES]
        self.assertGreater(len(names), 140)
        self.assertEqual(len(names), len(set(names)))
        rules = [{'target': f'f{index}', 'source': f'{name}(${{input.v}})'} for index, (name, _) in enumerate(ENTRIES)]
        unsupported = [error for error in validate_mapping_rules(rules) if 'unsupported mapper function' in error]
        self.assertEqual(unsupported, [])

    def test_signature_names_match_the_catalog_name(self):
        for name, signature in ENTRIES:
            with self.subTest(name=name):
                self.assertTrue(signature.startswith(name + '('), signature)

    def test_edge_and_wrong_type_arguments_fail_as_mapping_errors(self):
        for name, _ in ENTRIES:
            if name in ('uuid', 'currentDate', 'currentTime', 'currentDateTime', 'now'):
                continue
            for label, value in EDGE_VALUES.items():
                with self.subTest(name=name, value=label):
                    try:
                        apply_function(name, value, [])
                    except (ValueError, ArithmeticError, MappingExecutionLimit):
                        pass  # A mapping error the user can read.

    def test_wrong_arguments_name_the_function(self):
        cases = [('padLeft', 'x', [], 'padLeft: a required argument is missing'),
                 ('add', {'a': 1}, [1], 'add: cannot use object, number here'),
                 ('number', None, [], 'number: expected a number, but a source value is missing or null'),
                 ('number', 'abc', [], "number: expected a number, received text 'abc'"),
                 # first({...}) now returns the object: a single XML occurrence is one item
                 # (test_datacompose_round3_functions.XmlShapedDataTests).
                 ('greaterThan', 'a', [None], 'greaterThan: cannot use text, null here'),
                 ('jsonPointer', {}, [], 'jsonPointer: a required argument is missing')]
        for name, value, args, message in cases:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, re.escape(message)):
                apply_function(name, value, args)

    def test_map_and_test_reports_readable_field_errors(self):
        result = mapper_test({'input': {'a': 'x', 'rows': [{'v': 'bad'}, {'v': 2}]}, 'options': {'onMappingError': 'skip-field'},
                              'mappings': [{'target': 'n', 'source': 'number(${input.a})'},
                                           {'target': 'rows', 'operator': 'for-each', 'source': '${input.rows}'},
                                           {'target': 'rows.v', 'source': 'multiply(${input.rows.v}, 2)'},
                                           {'target': 'ok', 'source': '"fine"'}]})
        self.assertEqual(result['output'], {'ok': 'fine', 'rows': [{}, {'v': 4}]})
        self.assertEqual({error['target']: error['message'] for error in result['mappingErrors']},
                         {'n': "number: expected a number, received text 'x'",
                          'rows[1].v': "multiply: expected a number, received text 'bad'"})


if __name__ == '__main__':
    unittest.main()
