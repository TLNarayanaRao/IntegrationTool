"""Text that Render wrote and Parse read back differently."""
import unittest
from decimal import Decimal

from app.runtime import WorkflowRuntime
from app.yaml_documents import execute as yaml


def flat(operation, value, **config):
    context = {'last': value, 'vars': {}, 'input': value, 'properties': {}, 'context': {}, 'activities': {}, 'logs': [], 'formatCursors': {}}
    return WorkflowRuntime().run_format('flat', operation, {'operation': operation, 'trimValues': False, 'skipBlankLines': False, **config}, context)


class DelimitedTests(unittest.TestCase):
    def trip(self, rows, delimiter):
        text = flat('render', rows, delimiter=delimiter)['text']
        self.assertEqual(flat('parse', text, delimiter=delimiter)['records'], rows, text)
        return text

    def test_a_value_that_ends_like_the_separator(self):
        self.assertEqual(self.trip([{'a': 'x|', 'b': 'y'}], '||'), 'a||b\n"x|"||y')
        self.trip([{'a': 'x|', 'b': 'line\nbreak'}, {'a': '|', 'b': '|z'}], '||')
        self.trip([{'a': '1~*', 'b': '~'}, {'a': '~*', 'b': ''}], '~*~')
        self.assertEqual(self.trip([{'a': 'x|y', 'b': 'z'}], '||'), 'a||b\nx|y||z')  # needs no quotes

    def test_an_empty_record_of_one_column_is_kept(self):
        self.trip([{'a': ''}, {'a': 'x'}, {'a': ''}], '||')


class YamlTests(unittest.TestCase):
    def test_unicode_line_breaks_survive(self):
        for mark in ('\x85', '\u2028', '\u2029'):
            value = {'v': f'a{mark}b', mark: [mark, f'x\n{mark}y']}
            self.assertEqual(yaml('yaml_parse', {}, yaml('yaml_render', {}, value))['data'], value)
        self.assertEqual(yaml('yaml_render', {}, {'v': 'plain \u00e9 \U0001f600'})['text'], 'v: plain \u00e9 \U0001f600\n')

    def test_an_amount_keeps_all_its_digits(self):
        data = yaml('yaml_parse', {}, 'total: 12345678901234567.89\nrate: 1.10\nbig: -1.5e3\nnone: .inf\ntyped: !!float 3\n')['data']
        self.assertEqual(data, {'total': Decimal('12345678901234567.89'), 'rate': 1.1, 'big': -1500.0, 'none': None, 'typed': 3.0})
        self.assertIsInstance(data['rate'], float)
        self.assertIn('total: 12345678901234567.89', yaml('yaml_render', {}, data)['text'])


if __name__ == '__main__':
    unittest.main()
