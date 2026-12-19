"""DataCompose audit: exact amounts, rounding and literal parity between the
DataCompose mapper and activity Input mappings."""
import unittest
from decimal import Decimal

from app.mapper import apply_function, execute
from app.runtime import WorkflowRuntime
from app.transformation import differences, run_cases


def ctx(**input_values):
    return {'input': input_values, 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}


class DecimalArithmeticTests(unittest.TestCase):
    def test_money_arithmetic_is_calculated_as_written(self):
        cases = [('add', 0.1, 0.2, 0.3), ('subtract', 1.1, 0.9, 0.2), ('multiply', 19.99, 3, 59.97),
                 ('multiply', 1.1, 1.1, 1.21), ('divide', 0.3, 0.1, 3.0), ('add', '0.1', 0.2, 0.3),
                 ('subtract', 100, 99.99, 0.01), ('mod', 0.3, 0.1, 0.0), ('mod', -5.5, 2, 0.5)]
        for name, left, right, expected in cases:
            with self.subTest(name=name, left=left, right=right):
                result = apply_function(name, left, [right])
                self.assertEqual(result, expected)
                self.assertIs(type(result), float)

    def test_integer_and_decimal_arithmetic_keep_their_types(self):
        self.assertEqual(apply_function('add', 12, [3]), 15)
        self.assertIs(type(apply_function('add', 12, [3])), int)
        self.assertEqual(apply_function('divide', 12, [3]), 4.0)
        self.assertAlmostEqual(apply_function('divide', 1, [3]), 1 / 3)
        self.assertEqual(apply_function('add', Decimal('12345678901234567.89'), [0.01]), Decimal('12345678901234567.90'))
        with self.assertRaisesRegex(ZeroDivisionError, 'division by zero'):
            apply_function('divide', 0.5, [0.0])
        with self.assertRaisesRegex(ValueError, 'non-finite'):
            apply_function('multiply', 1e308, [10.0])

    def test_missing_operand_reports_a_clear_message(self):
        for value in (None, '', '  '):
            with self.assertRaisesRegex(ValueError, 'missing or empty'):
                apply_function('add', value, [1])

    def test_round_uses_the_written_value_and_xpath_halves(self):
        cases = [(2.675, 2, 2.68), (1.005, 2, 1.01), (2.5, 0, 3.0), (-2.5, 0, -2.0), (0.5, 0, 1.0),
                 (-2.675, 2, -2.67), (12.345, 2, 12.35), (1234.5, -1, 1230.0), (1235.0, -1, 1240.0)]
        for value, places, expected in cases:
            with self.subTest(value=value, places=places):
                result = apply_function('round', value, [places])
                self.assertEqual(result, expected)
                self.assertIs(type(result), float)
        self.assertEqual(apply_function('round', '2.675', [2]), 2.68)
        self.assertEqual(apply_function('round', Decimal('2.665'), [2]), 2.67)
        self.assertEqual(apply_function('round', Decimal('12345678901234567.885'), [2]), Decimal('12345678901234567.89'))

    def test_mapping_expressions_use_exact_arithmetic(self):
        rules = [{'target': 'total', 'source': 'multiply(${input.price}, ${input.qty})'},
                 {'target': 'net', 'source': 'subtract(${input.gross}, ${input.tax})'},
                 {'target': 'rounded', 'source': 'round(multiply(${input.price}, 1.075), 2)'}]
        result = execute(ctx(price=19.99, qty=3, gross=10.0, tax=1.7), rules)
        self.assertEqual(result, {'total': 59.97, 'net': 8.3, 'rounded': 21.49})


class InputMappingLiteralParityTests(unittest.TestCase):
    def setUp(self):
        self.runtime = WorkflowRuntime()

    def both(self, expression, context):
        runtime = self.runtime.map_input_values({'out': expression}, context).get('out')
        mapper = execute(context, [{'target': 'out', 'source': expression}], {'nullPolicy': 'keep'}).get('out')
        return runtime, mapper

    def test_function_literals_keep_exact_decimals_and_leading_zeros(self):
        for expression, expected in [('add(1, 12345678901234567.89)', Decimal('12345678901234568.89')),
                                     ('concat(007, "-", 0042)', '007-0042'),
                                     ('add(0.1, 0.2)', 0.3),
                                     ('concat(1.50, "")', '1.5')]:
            with self.subTest(expression=expression):
                runtime, mapper = self.both(expression, ctx())
                self.assertEqual(runtime, expected)
                self.assertEqual(mapper, expected)
                self.assertIs(type(runtime), type(expected))


class SavedTestCaseExactnessTests(unittest.TestCase):
    def test_json_test_cases_keep_exact_amounts_like_map_and_test(self):
        config = {'mappings': [{'target': 'amount', 'source': '${input.amount}'},
                               {'target': 'total', 'source': 'add(${input.amount}, ${input.fee})'}]}
        text = '{"amount": 12345678901234567.89, "fee": 0.01}'
        passing = run_cases(config, [{'name': 'exact', 'inputJson': text,
                                      'expectedJson': '{"amount": 12345678901234567.89, "total": 12345678901234567.90}'}])
        self.assertTrue(passing['passed'], passing)
        self.assertEqual(passing['results'][0]['output']['amount'], Decimal('12345678901234567.89'))
        # A float would have rounded both sides to the same value and hidden this mismatch.
        failing = run_cases(config, [{'name': 'off by a cent', 'inputJson': text,
                                      'expectedJson': '{"amount": 12345678901234567.88, "total": 12345678901234567.90}'}])
        self.assertFalse(failing['passed'])
        self.assertEqual([item['path'] for item in failing['results'][0]['differences']], ['$/amount'])

    def test_differences_compare_decimal_and_float_numbers_by_value(self):
        self.assertEqual(differences({'a': 1.5, 'b': 2}, {'a': Decimal('1.5'), 'b': Decimal('2')}), [])
        self.assertEqual(len(differences({'a': 1.5}, {'a': Decimal('1.6')})), 1)
        self.assertEqual(len(differences({'a': True}, {'a': 1})), 1)


class IntegerCoercionTests(unittest.TestCase):
    def test_whole_number_text_coerces_and_fractions_are_rejected_clearly(self):
        rule = {'target': 'n', 'source': '${input.v}', 'targetType': 'integer'}
        for value, expected in (('12', 12), ('12.0', 12), (' 1e3 ', 1000), ('007', 7), (-4.0, -4)):
            with self.subTest(value=value):
                self.assertEqual(execute(ctx(v=value), [rule]), {'n': expected})
        with self.assertRaisesRegex(ValueError, 'without losing precision'):
            execute(ctx(v='1.5'), [rule])
        with self.assertRaisesRegex(ValueError, "Cannot coerce 'abc' to integer"):
            execute(ctx(v='abc'), [rule])
        with self.assertRaisesRegex(ValueError, '4096 digits'):
            execute(ctx(v='1e5000'), [rule])


if __name__ == '__main__':
    unittest.main()
