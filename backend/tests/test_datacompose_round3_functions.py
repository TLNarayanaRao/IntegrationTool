"""DataCompose round 3: edge cases in the function catalog that were still wrong.

Each test names the symptom it guards. Numbers stay exact, data from XML (numeric text,
single occurrences) behaves like the equivalent JSON, and bad input fails with a clear
mapping error instead of a raw Python exception or a silent NaN."""
import unittest
from decimal import Decimal

from app.mapper import MappingExecutionLimit, apply_function as call, execute


class ExactNumberTests(unittest.TestCase):
    def test_clamp_keeps_large_integers_and_exact_decimals(self):
        # Was float(): 12345678901234567890 became 1.2345678901234567e+19.
        self.assertEqual(call('clamp', 12345678901234567890, [0, 10 ** 30]), 12345678901234567890)
        self.assertEqual(call('clamp', '12345678901234567.89', [0, 10 ** 30]), Decimal('12345678901234567.89'))
        self.assertEqual(call('clamp', 120, [0, 100]), 100.0)  # documented example unchanged
        self.assertEqual(call('clamp', '0.1', [0, 1]), 0.1)

    def test_average_of_large_integers_is_exact(self):
        # Was 6.172839450617284e+18.
        self.assertEqual(call('average', [12345678901234567891, 1]), 6172839450617283946)
        self.assertEqual(call('average', [2 ** 60, 2 ** 60 + 1]), Decimal(2 ** 61 + 1) / 2)
        self.assertEqual(call('average', [3, 1, 2]), 2.0)  # documented example unchanged

    def test_extra_operands_are_not_silently_dropped(self):
        # multiply(qty, price, 1.1) ignored 1.1.
        self.assertEqual(call('multiply', 2, [2.5, 1.1]), 5.5)
        self.assertEqual(call('add', 0.1, [0.2, 0.3]), 0.6)
        self.assertEqual(call('add', '12345678901234567.89', [0.01, 1]), Decimal('12345678901234568.90'))
        for name in ('subtract', 'divide'):
            with self.subTest(name), self.assertRaisesRegex(ValueError, f'{name} takes exactly two numbers'):
                call(name, 10, [2, 1])

    def test_integer_results_are_bounded(self):
        with self.assertRaisesRegex(ValueError, '4096 digits'):
            call('multiply', 10 ** 4000, [10 ** 4000])
        with self.assertRaisesRegex(ValueError, '4096 digits'):
            call('sum', [10 ** 4100, 1])

    def test_non_finite_text_is_rejected_not_turned_into_nan(self):
        # mod("1e999", 7) returned NaN; floor("inf") raised a raw OverflowError.
        for name, value in (('mod', '1e999'), ('floor', 'inf'), ('ceiling', 'nan'), ('abs', '-inf')):
            with self.subTest(name), self.assertRaisesRegex(ValueError, 'finite number'):
                call(name, value, [7] if name == 'mod' else [])

    def test_overflow_and_decimal_errors_name_the_function(self):
        for name, value, args in (('power', 10, [400]), ('sqrt', 10 ** 400, []),
                                  ('roundHalfToEven', '2.5', [10 ** 9]), ('roundHalfToEven', 2.5, [-10 ** 6])):
            with self.subTest(name), self.assertRaisesRegex(ValueError, f'^{name}: the result is outside'):
                call(name, value, args)
        with self.assertRaises(ZeroDivisionError):  # unchanged: callers rely on the type
            call('divide', 1, [0])


class XmlShapedDataTests(unittest.TestCase):
    def test_numeric_text_compares_as_a_number_like_conditions(self):
        # greaterThan("10", 9) raised "cannot use text, number here"; the condition "10" > 9 is true.
        self.assertIs(call('greaterThan', '10', [9]), True)
        self.assertIs(call('lessOrEqual', '12345678901234567.89', [12345678901234568]), True)
        self.assertIs(call('equal', '200', [200]), True)
        self.assertIs(call('notEqual', '200.0', [200]), False)
        self.assertIs(call('greaterThan', '10', ['9']), False)  # text with text still compares as text
        self.assertIs(call('deepEqual', '1', [1]), False)       # structural equality is unchanged
        output = execute({'input': {'qty': '10'}}, [
            {'target': 'f', 'source': 'greaterThan(${input.qty}, 9)'},
            {'target': 'c', 'operator': 'if', 'condition': '${input.qty} > 9', 'source': 'true'}])
        self.assertEqual(output, {'f': True, 'c': True})

    def test_a_single_occurrence_is_one_item(self):
        # XML with one <line> gives an object. count returned its number of fields; first/last failed.
        line = {'sku': 'A', 'qty': 2, 'price': 3}
        self.assertEqual(call('count', line), 1)
        self.assertEqual(call('first', line), line)
        self.assertEqual(call('last', line), line)
        self.assertEqual(call('count', [line, line]), 2)
        # A single text occurrence: first("Ada") returned "A".
        self.assertEqual(call('first', 'Ada'), 'Ada')
        self.assertEqual(call('last', 'Ada'), 'Ada')
        self.assertIsNone(call('first', None))
        self.assertEqual(call('first', ['Ada', 'Grace']), 'Ada')
        output = execute({'input': {'order': {'line': line}}}, [
            {'target': 'n', 'source': 'count(${input.order.line})'},
            {'target': 'sku', 'source': '${input.order.line.sku}'},
            {'target': 'first', 'source': 'first(${input.order.line})'}])
        self.assertEqual(output, {'n': 1, 'sku': 'A', 'first': line})


class TextFunctionTests(unittest.TestCase):
    def test_text_arguments_use_the_mapping_text_form(self):
        # prefix(x, null) gave "Nonex"; suffix(x, true) gave "xTrue".
        self.assertEqual(call('prefix', 'x', [None]), 'x')
        self.assertEqual(call('suffix', 'x', [True]), 'xtrue')
        self.assertIs(call('startsWith', 'true story', [True]), True)
        self.assertIs(call('contains', 'None', ['None']), True)
        self.assertIs(call('endsWith', 'abc', [None]), True)  # every text ends with ""
        self.assertEqual(call('compare', 'false', [False]), 0)

    def test_substring_follows_xpath_positions(self):
        self.assertEqual(call('substring', 'Mina', [2, 2]), 'in')  # documented example
        # A start of 0 or less still uses up the length, as in fn:substring.
        self.assertEqual(call('substring', 'hello', [0, 3]), 'he')
        self.assertEqual(call('substring', 'hello', [-1, 3]), 'h')
        # Fractional positions round half up; numeric text is accepted.
        self.assertEqual(call('substring', 'hello', [1.5, 2]), 'el')
        self.assertEqual(call('substring', 'hello', ['2.0', '2']), 'el')
        self.assertEqual(call('substring', 'hello', [2]), 'ello')
        self.assertEqual(call('substring', 'a\U0001F600bc', [2, 1]), '\U0001F600')  # code points, not UTF-16 units
        self.assertEqual(call('substring', 'abc', [10 ** 30, 10 ** 30]), '')
        with self.assertRaisesRegex(ValueError, 'substring start must be a number'):
            call('substring', 'abc', [None])


class SafetyLimitTests(unittest.TestCase):
    def test_deeply_nested_json_fails_as_a_limit(self):
        # Was a raw RecursionError ("Stack overflow ... while decoding a JSON array").
        with self.assertRaisesRegex(MappingExecutionLimit, 'jsonParse: the value is nested too deeply'):
            call('jsonParse', '[' * 100000 + ']' * 100000)

    def test_limits_are_not_hidden_by_skip_field(self):
        with self.assertRaises(MappingExecutionLimit):
            execute({'input': {'doc': '[' * 100000 + ']' * 100000}}, [{'target': 'x', 'source': 'jsonParse(${input.doc})'}],
                    {'onMappingError': 'skip-field'})


class DaylightSavingTests(unittest.TestCase):
    def test_a_local_time_skipped_by_dst_moves_forward(self):
        # 02:30 does not exist in New York on 8 March 2026; it was returned as 02:30-05:00.
        self.assertEqual(call('parseDate', '2026-03-08 02:30', ['yyyy-MM-dd HH:mm', 'America/New_York']),
                         '2026-03-08T03:30:00-04:00')
        # An ambiguous time takes the first (daylight) occurrence; ordinary times are unchanged.
        self.assertEqual(call('parseDate', '2026-11-01 01:30', ['yyyy-MM-dd HH:mm', 'America/New_York']),
                         '2026-11-01T01:30:00-04:00')
        self.assertEqual(call('parseDate', '2026-07-01 12:00', ['yyyy-MM-dd HH:mm', 'Europe/Berlin']),
                         '2026-07-01T12:00:00+02:00')
        self.assertEqual(call('parseDate', '01/02/2026', ['dd/MM/yyyy']), '2026-02-01T00:00:00+00:00')


if __name__ == '__main__':
    unittest.main()
