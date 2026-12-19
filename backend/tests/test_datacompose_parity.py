"""DataCompose audit: one broad mapping corpus gives the same output in Map & Test,
the Studio runtime (run and debug), activity Input mappings and the exported
Python engine."""
import json
import unittest
from decimal import Decimal

from app.json_exact import dumps_exact

from tests import test_python_mapper_parity as parity  # module import: do not re-run its tests here

SAMPLE = {
    'orders': [
        {'id': 'O1', 'cust': 'C1', 'date': '2026-03-01T10:00:00+01:00', 'code': '007',
         'lines': [{'sku': 'A', 'qty': 2, 'price': 19.99}, {'sku': 'B', 'qty': 1, 'price': 0.1}]},
        {'id': 'O2', 'cust': 'C2', 'date': '2026-03-02', 'code': '042', 'lines': {'sku': 'C', 'qty': 3, 'price': 0.2}},
        {'id': 'O3', 'cust': 'C1', 'date': '2026-03-03', 'code': '100', 'lines': []},
    ],
    'name': 'Zoë Ünïcode',
    'fee': 0.3,
}
RULES = [
    dict(target='orders', operator='for-each', source='${input.orders}', sortBy='id', sortOrder='descending'),
    dict(target='orders.id', source='${input.orders.id}'),
    dict(target='orders.code', source='${input.orders.code}'),
    dict(target='orders.n', source='position()'),
    dict(target='orders.day', source='formatDate(${input.orders.date}, "yyyy-MM-dd")'),
    dict(target='orders.lines', operator='for-each', source='${input.orders.lines}'),
    dict(target='orders.lines.sku', source='${input.orders.lines.sku}'),
    dict(target='orders.lines.total', source='multiply(${input.orders.lines.qty}, ${input.orders.lines.price})'),
    dict(target='orders.lines.parent', source='${input.orders.id}'),
    dict(target='allLines', operator='for-each', source='${input.orders.lines}'),
    dict(target='allLines.sku', source='${input.orders.lines.sku}'),
    dict(target='byCustomer', operator='for-each-group', source='${input.orders}', groupBy='cust'),
    dict(target='byCustomer.cust', source='current-grouping-key()'),
    dict(target='byCustomer.count', source='count(current-group())'),
    dict(target='label', source='concat(upperCase(${input.name}), " / ", 007)'),
    dict(target='fees', source='add(${input.fee}, 0.1)'),
    dict(target='rounded', source='round(2.675, 2)'),
    dict(target='half', source='round(2.5)'),
    dict(target='exact', source='add(12345678901234567.89, 0.01)'),
    dict(target='fallback', source='default(${input.missing}, "none")'),
    dict(target='flag', operator='if', condition="${input.fee} > 0.2", source='"high"'),
]
EXPECTED = {
    'orders': [
        {'id': 'O3', 'code': '100', 'n': 1, 'day': '2026-03-03', 'lines': []},
        {'id': 'O2', 'code': '042', 'n': 2, 'day': '2026-03-02',
         'lines': [{'sku': 'C', 'total': 0.6, 'parent': 'O2'}]},
        {'id': 'O1', 'code': '007', 'n': 3, 'day': '2026-03-01',
         'lines': [{'sku': 'A', 'total': 39.98, 'parent': 'O1'}, {'sku': 'B', 'total': 0.1, 'parent': 'O1'}]},
    ],
    'allLines': [{'sku': 'A'}, {'sku': 'B'}, {'sku': 'C'}],
    'byCustomer': [{'cust': 'C1', 'count': 2}, {'cust': 'C2', 'count': 1}],
    'label': 'ZOË ÜNÏCODE / 007', 'fees': 0.4, 'rounded': 2.68, 'half': 3.0,
    'exact': Decimal('12345678901234567.90'), 'fallback': 'none', 'flag': 'high',
}


class DataComposeParityTests(unittest.TestCase):
    maxDiff = None
    project = parity.PythonMapperParityTests.project
    exported_result = parity.PythonMapperParityTests.exported_result
    assert_studio = parity.PythonMapperParityTests.assert_studio

    def test_map_and_test_matches_the_documented_corpus(self):
        from app.main import mapper_test
        preview = mapper_test({'input': SAMPLE, 'mappings': RULES})
        self.assertEqual(preview['output'], EXPECTED)
        self.assertIn('"exact": 12345678901234567.90', preview['outputText'])

    def test_input_mappings_match_map_and_test(self):
        from app.runtime import WorkflowRuntime
        inputs = {rule['target']: ({'$rule': rule['operator'], **{k: v for k, v in rule.items() if k not in ('target', 'operator')}}
                                   if 'operator' in rule else rule['source']) for rule in RULES}
        context = {'input': json.loads(json.dumps(SAMPLE)), 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}
        self.assertEqual(WorkflowRuntime().map_input_values(inputs, context), EXPECTED)

    def test_runtime_debug_and_exported_engine_match_map_and_test(self):
        import sys
        import tempfile
        from pathlib import Path
        from app.raw_python import engine_python_files
        project = self.project(RULES, {'result': '${last}'})
        self.assert_studio(project, SAMPLE, EXPECTED)
        files = engine_python_files(project, {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            run = parity.run_archive([sys.executable, '-m', 'application.main'], directory, SAMPLE)
        self.assertEqual(run.returncode, 0, run.stderr)
        # The archive prints JSON; compare exactly, with every decimal as written.
        self.assertEqual(json.loads(run.stdout, parse_float=Decimal), json.loads(dumps_exact(EXPECTED), parse_float=Decimal))
        self.assertIn('12345678901234567.90', run.stdout)


if __name__ == '__main__':
    unittest.main()
