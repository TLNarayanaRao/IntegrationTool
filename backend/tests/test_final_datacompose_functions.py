"""Final review: DataCompose function semantics agree across DataCompose and activity Input mappings."""
import unittest

from app.mapper import apply_function as call, execute
from app.runtime import WorkflowRuntime


class SingleTextOccurrenceTests(unittest.TestCase):
    def test_count_of_a_single_text_occurrence_is_one(self):
        # XML with one <line>ABC</line> gives the text "ABC". first/last already treat it as one item;
        # count returned the number of characters (3).
        self.assertEqual(call('count', 'ABC'), 1)
        self.assertEqual(call('count', ['ABC', 'DEF']), 2)
        self.assertEqual(call('count', None), 0)
        data = {'order': {'line': 'ABC'}}
        rule = 'count(${input.order.line})'
        self.assertEqual(execute({'input': data}, [{'target': 'n', 'source': rule}]), {'n': 1})
        mapped = WorkflowRuntime().map_input_values({'n': rule}, {'input': data, 'vars': {}, 'activities': {}})
        self.assertEqual(mapped, {'n': 1})


if __name__ == '__main__':
    unittest.main()
