"""DataCompose audit: repeating structures behave the same in the DataCompose
mapper and in activity Input mappings."""
import json
import unittest

from app.mapper import execute, get_path
from app.runtime import WorkflowRuntime


ORDERS = [
    {'id': 'O1', 'cust': 'C1', 'lines': [{'sku': 'A', 'qty': 2, 'price': 1.1, 'taxes': [{'rate': 0.1}, {'rate': 0.05}]},
                                       {'sku': 'B', 'qty': 1, 'price': 2.2, 'taxes': []}]},
    {'id': 'O2', 'cust': 'C2', 'lines': {'sku': 'C', 'qty': 5, 'price': 3, 'taxes': {'rate': 0.2}}},  # XML single occurrence
    {'id': 'O3', 'cust': 'C1', 'lines': []},
    {'id': 'O4', 'cust': 'C2'},
]


def context():
    return {'input': {'orders': json.loads(json.dumps(ORDERS)), 'empty': [], 'single': {'id': 'S'}},
            'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}


def input_mappings(rules):
    """The activity Input tab stores the same rules keyed by target."""
    result = {}
    for rule in rules:
        rule = dict(rule)
        target, operator = rule.pop('target'), rule.pop('operator', None)
        result[target] = {'$rule': operator, **rule} if operator else rule['source']
    return result


class LoopParityTests(unittest.TestCase):
    def assert_both(self, rules, expected):
        runtime = WorkflowRuntime().map_input_values(input_mappings(rules), context())
        mapper = execute(context(), rules)
        self.assertEqual(mapper, expected)
        self.assertEqual(runtime, expected)

    def test_get_path_flattens_only_when_asked(self):
        self.assertEqual(get_path({'o': ORDERS}, 'o.lines.sku'), [['A', 'B'], 'C', [], None])
        self.assertEqual(get_path({'o': ORDERS}, 'o.lines.sku', flatten=True), ['A', 'B', 'C'])
        self.assertEqual(get_path({'o': ORDERS}, 'o.lines.taxes.rate', flatten=True), [0.1, 0.05, 0.2])
        self.assertEqual(get_path({'o': ORDERS}, 'o', flatten=True), ORDERS)

    def test_repeating_rule_over_a_nested_collection_flattens_it(self):
        # Previously Input mappings produced [] and DataCompose one list per order.
        self.assert_both([
            {'target': 'all', 'operator': 'for-each', 'source': '${input.orders.lines}'},
            {'target': 'all.sku', 'source': '${input.orders.lines.sku}'},
            {'target': 'all.amount', 'source': 'multiply(${input.orders.lines.qty}, ${input.orders.lines.price})'},
        ], {'all': [{'sku': 'A', 'amount': 2.2}, {'sku': 'B', 'amount': 2.2}, {'sku': 'C', 'amount': 15}]})

    def test_two_level_flattening_and_copy_of(self):
        self.assert_both([
            {'target': 'rates', 'operator': 'for-each', 'source': '${input.orders.lines.taxes}'},
            {'target': 'rates.r', 'source': '${input.orders.lines.taxes.rate}'},
            {'target': 'copied', 'operator': 'copy-of', 'source': '${input.orders.lines.taxes}'},
        ], {'rates': [{'r': 0.1}, {'r': 0.05}, {'r': 0.2}],
            'copied': [{'rate': 0.1}, {'rate': 0.05}, {'rate': 0.2}]})

    def test_inner_loop_over_a_grandchild_collection_flattens_within_the_parent(self):
        self.assert_both([
            {'target': 'out', 'operator': 'for-each', 'source': '${input.orders}'},
            {'target': 'out.id', 'source': '${input.orders.id}'},
            {'target': 'out.rates', 'operator': 'for-each', 'source': '${input.orders.lines.taxes}'},
            {'target': 'out.rates.r', 'source': '${input.orders.lines.taxes.rate}'},
        ], {'out': [{'id': 'O1', 'rates': [{'r': 0.1}, {'r': 0.05}]}, {'id': 'O2', 'rates': [{'r': 0.2}]},
                    {'id': 'O3', 'rates': []}, {'id': 'O4', 'rates': []}]})

    def test_nested_loops_single_occurrence_empty_and_absent_collections(self):
        self.assert_both([
            {'target': 'out', 'operator': 'for-each', 'source': '${input.orders}'},
            {'target': 'out.orderId', 'source': '${input.orders.id}'},
            {'target': 'out.lines', 'operator': 'for-each', 'source': '${input.orders.lines}'},
            {'target': 'out.lines.sku', 'source': '${input.orders.lines.sku}'},
            {'target': 'out.lines.parent', 'source': '${input.orders.id}'},
            {'target': 'out.lines.n', 'source': 'position()'},
            {'target': 'out.lines.taxes', 'operator': 'for-each', 'source': '${input.orders.lines.taxes}'},
            {'target': 'out.lines.taxes.r', 'source': '${input.orders.lines.taxes.rate}'},
        ], {'out': [
            {'orderId': 'O1', 'lines': [{'sku': 'A', 'parent': 'O1', 'n': 1, 'taxes': [{'r': 0.1}, {'r': 0.05}]},
                                        {'sku': 'B', 'parent': 'O1', 'n': 2, 'taxes': []}]},
            {'orderId': 'O2', 'lines': [{'sku': 'C', 'parent': 'O2', 'n': 1, 'taxes': [{'r': 0.2}]}]},
            {'orderId': 'O3', 'lines': []}, {'orderId': 'O4', 'lines': []}]})

    def test_relative_paths_grouping_sorting_and_filtering(self):
        self.assert_both([
            {'target': 'rel', 'operator': 'for-each', 'source': '${input.orders}'},
            {'target': 'rel.lines', 'operator': 'for-each', 'source': './lines'},
            {'target': 'rel.lines.sku', 'source': './sku'},
            {'target': 'rel.lines.oid', 'source': '../id'},
            {'target': 'groups', 'operator': 'for-each-group', 'source': '${input.orders}', 'groupBy': 'cust'},
            {'target': 'groups.cust', 'source': 'current-grouping-key()'},
            {'target': 'groups.count', 'source': 'count(current-group())'},
            {'target': 'sorted', 'operator': 'for-each', 'source': '${input.orders}', 'sortBy': 'id', 'sortOrder': 'descending'},
            {'target': 'sorted.id', 'source': '${input.orders.id}'},
            {'target': 'c1', 'operator': 'for-each', 'source': 'filterBy(${input.orders}, "cust", "eq", "C1")'},
            {'target': 'c1.id', 'source': '${input.orders.id}'},
            {'target': 'c1.n', 'source': 'position()'},
        ], {'rel': [{'lines': [{'sku': 'A', 'oid': 'O1'}, {'sku': 'B', 'oid': 'O1'}]}, {'lines': [{'sku': 'C', 'oid': 'O2'}]},
                    {'lines': []}, {'lines': []}],
            'groups': [{'cust': 'C1', 'count': 2}, {'cust': 'C2', 'count': 2}],
            'sorted': [{'id': 'O4'}, {'id': 'O3'}, {'id': 'O2'}, {'id': 'O1'}],
            'c1': [{'id': 'O1', 'n': 1}, {'id': 'O3', 'n': 2}]})

    def test_index_access_and_single_object_loops(self):
        self.assert_both([
            {'target': 'first', 'source': '${input.orders[1].id}'},
            {'target': 'nested', 'source': '${input.orders[1].lines[2].sku}'},
            {'target': 'one', 'operator': 'for-each', 'source': '${input.single}'},
            {'target': 'one.x', 'source': '${input.single.id}'},
            {'target': 'none', 'operator': 'for-each', 'source': '${input.empty}'},
            {'target': 'none.x', 'source': '${input.empty.x}'},
        ], {'first': 'O1', 'nested': 'B', 'one': [{'x': 'S'}], 'none': []})


if __name__ == '__main__':
    unittest.main()
