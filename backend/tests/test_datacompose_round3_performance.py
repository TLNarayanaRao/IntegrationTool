"""DataCompose round 3: performance guards that count work instead of timing it.

- String and number literals in mapping expressions are parsed once per distinct text, not once
  per record (ast.literal_eval compiled every quoted literal for every record: about 100,000
  compilations for 20,000 orders with five literals).
- A lookup inside an Input-mapping loop builds each job lookup table once, not once per record
  (5,000 records x a 5,000-entry table copied 25 million entries).
"""
import ast
import types
import unittest
from unittest import mock

from app import mapper, runtime
from app.mapper import execute
from app.runtime import WorkflowRuntime


def orders(count):
    return {'input': {'orders': [{'id': i, 'cust': f'C{i % 7}', 'country': 'US' if i % 2 else 'DE',
                                  'lines': [{'qty': j + 1, 'price': 2.5} for j in range(2)]} for i in range(count)]},
            'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}


RULES = [
    {'target': 'out', 'operator': 'for-each', 'source': '${input.orders}'},
    {'target': 'out.label', 'source': 'concat(${input.orders.cust}, "-", ${input.orders.id}, "/", 7)'},
    {'target': 'out.country', 'source': 'lookupTable(${input.orders.country}, "countries", "?")'},
    {'target': 'out.flag', 'operator': 'if', 'condition': '${input.orders.id} > 2', 'source': '"yes"'},
    {'target': 'out.lines', 'operator': 'for-each', 'source': '${input.orders.lines}'},
    {'target': 'out.lines.total', 'source': 'multiply(${input.orders.lines.qty}, ${input.orders.lines.price}, 1.1)'},
]
OPTIONS = {'maxIterations': 10 ** 8, 'lookupTables': {'countries': {'US': 'United States', 'DE': 'Germany'}}}


class LiteralCacheTests(unittest.TestCase):
    def test_literals_are_parsed_once_per_distinct_text(self):
        mapper._cached_literal.cache_clear()
        with mock.patch.object(ast, 'literal_eval', wraps=ast.literal_eval) as parse:
            result = execute(orders(2000), RULES, OPTIONS)
        self.assertEqual(result['out'][3], {'label': 'C3-3/7', 'country': 'United States', 'flag': 'yes',
                                            'lines': [{'total': 2.75}, {'total': 5.5}]})
        # Five distinct quoted literals; previously one parse per literal per record (about 10,000).
        self.assertLessEqual(parse.call_count, 10)

    def test_quoted_literals_that_build_values_are_not_shared(self):
        # A cached literal must never be a mutable object shared between records.
        rule = [{'target': 'x', 'source': '"a", ["b"], "c"'}]
        first = mapper._cached_literal('"a", ["b"], "c"')
        self.assertEqual(first, ('eval', None))  # evaluated per use, never cached
        output = execute({'input': {}}, rule)
        output['x'][1].append('mutated')
        self.assertEqual(execute({'input': {}}, rule), {'x': ('a', ['b'], 'c')})

    def test_literal_semantics_are_unchanged(self):
        output = execute({'input': {}}, [
            {'target': 'zeros', 'source': '007'}, {'target': 'exact', 'source': '1.123456789012345678901'},
            {'target': 'int', 'source': '42'}, {'target': 'flag', 'source': 'true()'}, {'target': 'none', 'source': 'null'},
            {'target': 'quoted', 'source': "'it''s'"}, {'target': 'escaped', 'source': '"tab\\there"'}],
            {'nullPolicy': 'null'})
        self.assertEqual(output['zeros'], '007')
        self.assertEqual(str(output['exact']), '1.123456789012345678901')
        self.assertEqual((output['int'], output['flag'], output['none']), (42, True, None))
        self.assertEqual((output['quoted'], output['escaped']), ("its", 'tab\there'))


class LookupTableReuseTests(unittest.TestCase):
    def test_input_mapping_loops_build_lookup_tables_once(self):
        builds = 0
        original = runtime.LookupIndex.__init__

        def counting(self, *args, **kwargs):
            nonlocal builds
            builds += 1
            original(self, *args, **kwargs)

        project = types.SimpleNamespace(lookup_tables={'countries': {'*': {str(i): f'C{i}' for i in range(500)}}},
                                        active_environment='local', custom_functions=[])
        context = {'input': {'rows': [{'c': str(i % 500)} for i in range(1000)]}, 'last': {}, 'vars': {},
                   'properties': {}, 'activities': {}, 'project': project}
        with mock.patch.object(runtime.LookupIndex, '__init__', counting):
            output = WorkflowRuntime().map_input_values(
                {'out': {'$rule': 'for-each', 'source': '${input.rows}'},
                 'out.name': 'lookupTable(${input.rows.c}, "countries", "?")'}, context)
        self.assertEqual(output['out'][:2], [{'name': 'C0'}, {'name': 'C1'}])
        self.assertEqual(builds, 1)  # was 1,000: one copy of every table per record


if __name__ == '__main__':
    unittest.main()
