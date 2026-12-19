"""DataCompose audit: mapping time grows linearly with the number of records."""
import time
import unittest

from app.mapper import execute
from app.runtime import WorkflowRuntime

RULES = [
    {'target': 'out', 'operator': 'for-each', 'source': '${input.orders}'},
    {'target': 'out.id', 'source': '${input.orders.id}'},
    {'target': 'out.amount', 'source': 'multiply(${input.orders.amount}, 1.1)'},
    {'target': 'out.lines', 'operator': 'for-each', 'source': '${input.orders.lines}'},
    {'target': 'out.lines.sku', 'source': '${input.orders.lines.sku}'},
    {'target': 'out.lines.parent', 'source': '${input.orders.id}'},
    {'target': 'groups', 'operator': 'for-each-group', 'source': '${input.orders}', 'groupBy': 'cust'},
    {'target': 'groups.key', 'source': 'current-grouping-key()'},
    {'target': 'skus', 'operator': 'for-each', 'source': '${input.orders.lines}'},
    {'target': 'skus.sku', 'source': '${input.orders.lines.sku}'},
]
INPUTS = {rule['target']: ({'$rule': rule['operator'], **{k: v for k, v in rule.items() if k not in ('target', 'operator')}}
                           if 'operator' in rule else rule['source']) for rule in RULES}


def context(count):
    orders = [{'id': i, 'amount': i * 1.5, 'cust': f'C{i % 50}', 'lines': [{'sku': f'S{j}'} for j in range(2)]}
              for i in range(count)]
    return {'input': {'orders': orders}, 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}


def best_time(function, repeat=2):
    timings = []
    for _ in range(repeat):
        started = time.perf_counter()
        function()
        timings.append(time.perf_counter() - started)
    return min(timings)


class MappingScalingTests(unittest.TestCase):
    def assert_linear(self, run):
        small, large = context(1500), context(6000)
        run(small)  # warm caches
        ratio = best_time(lambda: run(large)) / best_time(lambda: run(small))
        # Four times the records: linear work is about 4x; quadratic work would be about 16x.
        self.assertLess(ratio, 7, f'mapping time grew {ratio:.1f}x for 4x the records')

    def test_datacompose_mapping_scales_linearly(self):
        result = execute(context(10), RULES)
        self.assertEqual(len(result['skus']), 20)
        self.assert_linear(lambda data: execute(data, RULES, {'maxIterations': 10 ** 7}))

    def test_input_mapping_scales_linearly(self):
        runtime = WorkflowRuntime()
        self.assertEqual(len(runtime.map_input_values(INPUTS, context(10))['skus']), 20)
        self.assert_linear(lambda data: runtime.map_input_values(INPUTS, data))

    def test_ten_thousand_records_map_within_budget(self):
        started = time.perf_counter()
        result = execute(context(10000), RULES, {'maxIterations': 10 ** 7})
        self.assertEqual(len(result['out']), 10000)
        self.assertLess(time.perf_counter() - started, 20)


if __name__ == '__main__':
    unittest.main()
