"""Round 33: values of a database compare with JSON and text, text beside XML comments, null and boolean arguments."""
import unittest
from datetime import date, datetime, time
from decimal import Decimal

from app.data_formats import DataFormats, json_from_xml
from app.mapper import _apply_function, evaluate_condition, mapping_group_identity
from lxml import etree

ROWS = [{'price': Decimal('19.99'), 'created': date(2024, 3, 5)}, {'price': Decimal('20.00'), 'created': date(2023, 1, 1)}]


def condition(text, **values):
    import json
    return evaluate_condition(text, lambda operand: values[operand[2:-1]] if operand.startswith('${') else json.loads(operand))


class DatabaseValues(unittest.TestCase):
    def test_an_exact_amount_equals_the_same_json_number(self):
        for text, expected in (('${p} = 19.99', True), ('${p} != 19.99', False), ('${p} <= 19.99', True), ('${p} > 19.99', False),
                               ('19.99 >= ${p}', True), ('${p} < 20', True), ('${p} = "19.99"', False), ('${p} = 19.98', False)):
            with self.subTest(text):
                self.assertIs(condition(text, p=Decimal('19.99')), expected)
        self.assertIs(_apply_function('equal', Decimal('19.99'), [19.99]), True)
        self.assertIs(_apply_function('greaterThan', Decimal('19.99'), [19.99]), False)
        self.assertEqual(_apply_function('switchCase', Decimal('19.99'), [19.99, 'hit', 'miss']), 'hit')
        self.assertEqual(mapping_group_identity(float('inf')), ('number', float('inf')))
        self.assertEqual(mapping_group_identity(1.0), mapping_group_identity(1))
        self.assertNotEqual(mapping_group_identity(True), mapping_group_identity(1))

    def test_records_are_filtered_joined_and_grouped(self):
        for mode, value, count in (('eq', 19.99, 1), ('ne', 19.99, 1), ('gt', 19.99, 1), ('gte', 19.99, 2), ('lt', 19.99, 0), ('lte', 19.99, 1)):
            with self.subTest(mode):
                self.assertEqual(len(_apply_function('filterBy', ROWS, ['price', mode, value])), count)
        self.assertEqual(len(_apply_function('joinBy', ROWS, [[{'cost': 19.99, 'n': 1}], 'price', 'cost'])), 1)
        for mode, count in (('eq', 1), ('gt', 0), ('gte', 1), ('lt', 1)):
            with self.subTest(mode):
                self.assertEqual(len(_apply_function('filterBy', ROWS, ['created', mode, '2024-03-05'])), count)
        self.assertEqual([row['created'].year for row in _apply_function('sortBy', ROWS, ['created'])], [2023, 2024])

    def test_a_date_equals_its_iso_text(self):
        for text, expected in (('${d} = "2024-03-05"', True), ('${d} >= "2024-01-01"', True), ('${d} < "2024-01-01"', False), ('${d} != "2024-03-05"', False)):
            with self.subTest(text):
                self.assertIs(condition(text, d=date(2024, 3, 5)), expected)
        self.assertIs(condition('${a} > ${b}', a=datetime(2024, 3, 5, 10), b=date(2024, 3, 5)), True)
        self.assertIs(condition('${a} > ${b}', a=datetime(2024, 3, 5, 10), b=datetime(2024, 3, 5, 9)), True)
        self.assertIs(condition('${a} = "10:30:00"', a=time(10, 30)), True)
        self.assertIs(condition('${a} > ${b}', a=date(2024, 3, 5), b=None), False)
        self.assertIs(_apply_function('greaterThan', date(2024, 3, 5), ['2024-01-01']), True)


class Arguments(unittest.TestCase):
    def test_null_and_boolean_arguments(self):
        for name, args, expected in (('replace', ['-', None], 'ab'), ('replace', ['-', True], 'atrueb'), ('replace', [None, 'x'], 'a-b'),
                                     ('replace', ['', '.'], '.a.-.b.'), ('matches', [None], False), ('tokenize', [None], ['a-b']),
                                     ('translate', ['-', None], 'ab'), ('substringBefore', ['-'], 'a')):
            with self.subTest(name=name, args=args):
                self.assertEqual(_apply_function(name, 'a-b', args), expected)
        self.assertEqual(_apply_function('substringBefore', 'aNoneb', [None]), '')

    def test_a_lookup_finds_a_boolean_key(self):
        tables = {'Flags': {'true': 'Y', 'false': 'N'}, 'Old': {'True': 'Y'}}
        self.assertEqual(_apply_function('lookupTable', True, ['Flags', '?'], lookup_tables=tables), 'Y')
        self.assertEqual(_apply_function('requireLookup', False, ['Flags'], lookup_tables=tables), 'N')
        self.assertEqual(_apply_function('lookupTable', True, ['Old', '?'], lookup_tables=tables), 'Y')


class XmlComments(unittest.TestCase):
    TEXT = '<o><id>5<!--k--></id><n>x<!--c-->y</n><p>a<?pi z?>b</p><i><!--only--><q>1</q></i></o>'

    def test_text_after_a_comment_is_kept(self):
        expected = {'id': '5', 'n': 'xy', 'p': 'ab', 'i': {'q': '1'}}
        root = etree.fromstring(self.TEXT)
        self.assertEqual(json_from_xml(root), expected)
        self.assertEqual(json_from_xml(root, tree_input=True), expected)
        self.assertEqual(DataFormats.xml_element_value(root), expected)
        self.assertIn(b'<!--c-->', etree.tostring(root))  # the document itself is not changed


if __name__ == '__main__':
    unittest.main()