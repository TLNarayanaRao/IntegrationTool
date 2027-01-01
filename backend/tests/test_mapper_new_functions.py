"""New DataCompose mapper functions and the exact-number/text fixes around them."""
import importlib.util
import json
import re
import unittest
from decimal import Decimal
from pathlib import Path

import backend.tests.test_python_mapper_parity as parity
from app.json_exact import dumps_exact
from app.mapper import MappingExecutionLimit, apply_function, execute, validate_mapping_rules


def run(expression, document=None, **options):
    """Evaluate one expression with nulls kept, as Map & Test does for a single field."""
    return execute(document or {'input': {}}, [{'target': 'r', 'source': expression}], {'nullPolicy': 'keep', **options})['r']


ROWS = [{'region': 'W', 'amount': 5, 'name': 'b'}, {'region': 'E', 'amount': 2.5, 'name': 'a'},
        {'region': 'W', 'amount': None, 'name': 'c'}, {'region': 'E', 'amount': 7, 'name': 'd'}]


class ExactNumberTests(unittest.TestCase):
    def test_numeric_literals_that_a_float_rounds_stay_exact(self):
        result = run('multiply(${input.qty}, 1.123456789012345678901)', {'input': {'qty': 2}})
        self.assertEqual(result, Decimal('2.246913578024691357802'))
        self.assertEqual(dumps_exact({'r': result}), '{"r": 2.246913578024691357802}')
        self.assertEqual(run('add(${input.v}, 0.01)', {'input': {'v': Decimal('12345678901234567.89')}}),
                         Decimal('12345678901234567.90'))
        self.assertEqual(run('subtract("12345678901234567.89", 12345678901234567)'), 0.89)
        self.assertEqual(run('divide(1, 3.000000000000000000001)'), Decimal('0.3333333333333333333332222222222222'))
        self.assertEqual(execute({}, [{'target': 's', 'source': '1.123456789012345678901'}])['s'],
                         Decimal('1.123456789012345678901'))

    def test_plain_float_and_integer_arithmetic_is_unchanged(self):
        # Like sum([0.1, 0.2]), add() calculates amounts as written, not in binary.
        self.assertEqual(run('add(0.1, 0.2)'), 0.3)
        self.assertEqual((run('multiply(12, 3)'), type(run('multiply(12, 3)'))), (36, int))
        self.assertEqual(run('divide(12, 3)'), 4.0)
        self.assertEqual(run('mod(-7, 3)'), 2)
        self.assertEqual(run('mod(-7.5, 2)'), 0.5)
        self.assertEqual(run('mod(${input.v}, 2)', {'input': {'v': Decimal('-7.5')}}), 0.5)
        with self.assertRaisesRegex(ZeroDivisionError, 'division by zero'):
            run('divide(${input.v}, 0)', {'input': {'v': Decimal('1.5')}})

    def test_aggregates_add_decimals_as_written(self):
        self.assertEqual(run('sum([0.1, 0.2])'), 0.3)
        self.assertEqual(run('average([0.1, 0.2, 0.3])'), 0.2)
        self.assertEqual((run('sum([1, 2, 3])'), type(run('sum([1, 2, 3])'))), (6, int))
        self.assertEqual(run('average([3, 1, 2])'), 2.0)
        self.assertEqual(run('sum(${input.v})', {'input': {'v': [Decimal('0.1000000000000000001'), 1]}}),
                         Decimal('1.1000000000000000001'))
        self.assertIsNone(run('min([])'))
        self.assertEqual(run('average([])'), 0)

    def test_number_targets_keep_integers_and_exact_decimals(self):
        for value, expected, kind in (('100', 100, int), ('1.50', 1.5, float), (Decimal('12345678901234567.89'),
                                      Decimal('12345678901234567.89'), Decimal), (Decimal('2.5'), 2.5, float)):
            with self.subTest(value=value):
                result = execute({'input': {'v': value}}, [{'target': 'r', 'source': '${input.v}', 'targetType': 'number'}])['r']
                self.assertEqual((result, type(result)), (expected, kind))
        self.assertEqual(run('number("100")'), 100)
        self.assertEqual(run('number("12345678901234567.89")'), Decimal('12345678901234567.89'))
        self.assertEqual(run('number("12.5")'), 12.5)

    def test_integer_targets_reject_fractional_decimals(self):
        rule = [{'target': 'r', 'source': '${input.v}', 'targetType': 'integer'}]
        self.assertEqual(execute({'input': {'v': Decimal('12')}}, rule)['r'], 12)
        with self.assertRaisesRegex(ValueError, 'without losing precision'):
            execute({'input': {'v': Decimal('12.5')}}, rule)

    def test_unquoted_leading_zero_literals_stay_text(self):
        output = execute({}, [{'target': 'a', 'source': '007'}, {'target': 'b', 'source': '0.5'},
                              {'target': 'c', 'source': '-0012'}, {'target': 'd', 'source': '0'}])
        self.assertEqual(output, {'a': '007', 'b': 0.5, 'c': '-0012', 'd': 0})
        self.assertEqual(run('concat("ID-", 00042)'), 'ID-00042')


class TextAndErrorFixTests(unittest.TestCase):
    def test_booleans_objects_and_arrays_become_json_text(self):
        self.assertEqual(run('string(true)'), 'true')
        self.assertEqual(run('concat("flag=", false, null)'), 'flag=false')
        self.assertEqual(run('join([true, 1, "x"], "|")'), 'true|1|x')
        self.assertEqual(run('string(${input.o})', {'input': {'o': {'a': [1, None]}}}), '{"a":[1,null]}')
        output = execute({'input': {'b': True}}, [{'target': 'r', 'source': '${input.b}', 'targetType': 'string'}])
        self.assertEqual(output, {'r': 'true'})

    def test_count_of_null_is_zero(self):
        self.assertEqual(run('count(null)'), 0)
        self.assertEqual(run('count(${input.missing})'), 0)
        self.assertEqual(run('count([1, 2])'), 2)

    def test_clear_errors_replace_python_internals(self):
        cases = [('hash("abc", "shake_128")', 'Unsupported hash algorithm'),
                 ('padLeft("1", 3, "")', 'needs a fill character'),
                 ('sort([3, "a"])', 'one comparable type; received number, text'),
                 ('top([3, "a"], 1)', 'one comparable type'),
                 ('year("garbage")', 'Expected an ISO date or timestamp'),
                 ('hexDecode("zz")', 'Expected hexadecimal digits')]
        for expression, message in cases:
            with self.subTest(expression=expression), self.assertRaisesRegex(ValueError, message):
                run(expression)
        self.assertEqual(run('hash("abc", "SHA-512")')[:8], 'ddaf35a1')
        self.assertEqual(run('hash("abc", "md5")'), '900150983cd24fb0d6963f7d28e17f72')


class DatePatternTests(unittest.TestCase):
    def test_format_date_supports_java_style_letters_zones_and_quoted_text(self):
        value = '2026-01-15T10:05:09.123456+05:30'
        self.assertEqual(run(f'formatDate("{value}", "EEE, dd MMM yyyy hh:mm:ss.SSS a XXX")'),
                         'Thu, 15 Jan 2026 10:05:09.123 AM +05:30')
        self.assertEqual(run(f'formatDate("{value}", "EEEE d MMMM yy H:m")'), 'Thursday 15 January 26 10:5')
        self.assertEqual(run('formatDate("2026-01-15", "yyyy-MM-dd\'T\'HH:mm:ss\'Z\'")'), '2026-01-15T00:00:00Z')
        self.assertEqual(run('formatDate("2026-01-15T10:00:00Z", "dd.MM.yyyy HH:mm XXX", "Asia/Kolkata")'),
                         '15.01.2026 15:30 +05:30')
        self.assertEqual(run('formatDate("2026-01-15T10:00:00Z", "HH:mm XXX")'), '10:00 Z')
        self.assertEqual(run('formatDate("2026-01-15T10:00:00-08:00", "XX X")'), '-0800 -08')
        self.assertEqual(run('formatDate("2026-01-15", "\'It\'\'s\' yyyy")'), "It's 2026")

    def test_existing_patterns_are_unchanged(self):
        self.assertEqual(run('formatDate("2026-01-15", "yyyy/MM/dd")'), '2026/01/15')
        self.assertEqual(run('formatDateTime("2026-01-15T11:42:18Z", "yyyy-MM-dd HH:mm:ss")'), '2026-01-15 11:42:18')
        self.assertEqual(run('formatDate("2026-01-15", "%Y.%m.%d")'), '2026.01.15')
        self.assertEqual(run('formatDate("2026-01-15", "yyyy-MM-ddT00")'), '2026-01-15T00')

    def test_parse_date_with_pattern_and_zone(self):
        self.assertEqual(run('parseDate("15/Jan/2026 3:04 PM", "dd/MMM/yyyy h:mm a")'), '2026-01-15T15:04:00+00:00')
        self.assertEqual(run('parseDate("12:30 am 01.02.26", "hh:mm a dd.MM.yy")'), '2026-02-01T00:30:00+00:00')
        self.assertEqual(run('parseDate("20260715", "yyyyMMdd", "America/New_York")'), '2026-07-15T00:00:00-04:00')
        self.assertEqual(run('parseDate("2026-01-15 10:00 +0100", "yyyy-MM-dd HH:mm X")'), '2026-01-15T10:00:00+01:00')
        self.assertEqual(run('parseDate("2026-01-15T10:00:00.5Z", "yyyy-MM-dd\'T\'HH:mm:ss.SX")'), '2026-01-15T10:00:00.500000+00:00')
        self.assertEqual(run('parseDate("2026-01-15")'), '2026-01-15T00:00:00+00:00')
        for value, pattern, message in (('31/02/2026', 'dd/MM/yyyy', 'not a valid date'),
                                        ('2026-01-15', 'dd/MM/yyyy', 'does not match'),
                                        ('', 'dd/MM/yyyy', 'empty value'),
                                        ('13:00 PM', 'hh:mm a', 'between 1 and 12')):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, message):
                apply_function('parseDate', value, [pattern])

    def test_time_zones_epochs_and_calendar_helpers(self):
        self.assertEqual(run('convertTimeZone("2026-03-29T00:30:00Z", "Europe/Berlin")'), '2026-03-29T01:30:00+01:00')
        self.assertEqual(run('convertTimeZone("2026-03-29T01:30:00Z", "Europe/Berlin")'), '2026-03-29T03:30:00+02:00')
        self.assertEqual(run('convertTimeZone("2026-01-15T10:00:00+05:30", "UTC")'), '2026-01-15T04:30:00+00:00')
        self.assertEqual(run('convertTimeZone("2026-01-15T10:00:00Z", "-0330")'), '2026-01-15T06:30:00-03:30')
        for zone in ('Mars/Base', '+25:00', '../etc'):
            with self.subTest(zone=zone), self.assertRaisesRegex(ValueError, 'convertTimeZone'):
                apply_function('convertTimeZone', '2026-01-15T10:00:00Z', [zone])
        self.assertEqual(run('toEpoch("1969-12-31T23:59:59.5Z", "milliseconds")'), -500)
        self.assertEqual(run('toEpoch("1969-12-31T23:59:59.5Z")'), -1)
        self.assertEqual(run('fromEpoch("1768435200123", "ms")'), '2026-01-15T00:00:00.123000+00:00')
        self.assertEqual(run('fromEpoch(-1)'), '1969-12-31T23:59:59+00:00')
        with self.assertRaisesRegex(ValueError, 'supported date range'):
            apply_function('fromEpoch', 10 ** 20, [])
        with self.assertRaisesRegex(ValueError, 'unit must be seconds or milliseconds'):
            apply_function('toEpoch', '2026-01-15', ['minutes'])
        self.assertEqual(run('isoWeek("2027-01-01")'), 53)
        self.assertEqual(run('dayOfWeek("2026-01-18")'), 7)
        self.assertEqual(run('lastDayOfMonth("2028-02-10T23:00:00Z")'), '2028-02-29')
        self.assertEqual(run('lastDayOfMonth("2100-02-01")'), '2100-02-28')
        self.assertTrue(run('isDate("2026-01-15T10:00:00Z")'))
        self.assertFalse(run('isDate("2026-02-30")'))
        self.assertFalse(run('isDate(null)'))
        self.assertFalse(run('isDate(20260115)'))
        self.assertTrue(run('isDate("15.01.2026", "dd.MM.yyyy")'))

    def test_business_day_arithmetic(self):
        self.assertEqual(run('addBusinessDays("2026-01-16", 1)'), '2026-01-19')
        self.assertEqual(run('addBusinessDays("2026-01-19", -1)'), '2026-01-16')
        self.assertEqual(run('addBusinessDays("2026-01-17", 0)'), '2026-01-17')
        self.assertEqual(run('addBusinessDays("2026-12-24", 2, ["2026-12-25", "2026-12-28"])'), '2026-12-30')
        self.assertEqual(run('addBusinessDays("2026-01-16T17:30:00+01:00", 1)'), '2026-01-19T17:30:00+01:00')
        self.assertEqual(run('businessDaysBetween("2026-01-16", "2026-01-30")'), 10)
        self.assertEqual(run('businessDaysBetween("2026-01-30", "2026-01-16")'), -10)
        self.assertEqual(run('businessDaysBetween("2026-12-24", "2026-12-31", ["2026-12-25", "2026-12-26"])'), 4)
        self.assertEqual(run('businessDaysBetween("2026-01-15", "2026-01-15")'), 0)
        # The two functions are inverse for business-day results.
        for days in (1, 5, 17, 260):
            end = apply_function('addBusinessDays', '2026-03-06', [days, ['2026-04-03']])
            self.assertEqual(apply_function('businessDaysBetween', '2026-03-06', [end, ['2026-04-03']]), days)
        with self.assertRaisesRegex(ValueError, 'whole number'):
            apply_function('addBusinessDays', '2026-01-16', [1.5])
        with self.assertRaisesRegex(ValueError, 'holidays must be an array'):
            apply_function('addBusinessDays', '2026-01-16', [1, '2026-01-19'])


class NumberFunctionTests(unittest.TestCase):
    def test_round_decimal_modes(self):
        cases = [((2.675, 2), 2.68), (('2.665', 2, 'HALF_EVEN'), 2.66), (('2.665', 2, 'half-down'), 2.66),
                 ((-2.5, 0), -3), ((-2.5, 0, 'HALF_EVEN'), -2), ((2.001, 2, 'UP'), 2.01), ((2.009, 2, 'DOWN'), 2.0),
                 ((-2.001, 2, 'CEILING'), -2.0), ((-2.001, 2, 'FLOOR'), -2.01), ((1234.5, -2), 1200),
                 (('12345678901234567.895', 2), Decimal('12345678901234567.90')), ((-0.004, 2), 0.0)]
        for args, expected in cases:
            with self.subTest(args=args):
                result = apply_function('roundDecimal', args[0], list(args[1:]))
                self.assertEqual((result, type(result)), (expected, type(expected)))
        self.assertEqual(str(apply_function('roundDecimal', -0.004, [2])), '0.0')
        self.assertIsNone(apply_function('roundDecimal', None, [2]))
        for args, message in (([2, 'BANKERS'], 'rounding must be'), ([2.5], 'whole number'), ([29], 'between')):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, message):
                apply_function('roundDecimal', 1, args)
        with self.assertRaisesRegex(ValueError, 'expects a number'):
            apply_function('roundDecimal', 'abc', [2])

    def test_format_number_patterns_and_locales(self):
        cases = [((1234567.891, '#,##0.00'), '1,234,567.89'), ((1234567.891, '#,##0.00', 'de-DE'), '1.234.567,89'),
                 ((1234567.891, '#,##0.00', 'fr-FR'), '1\u202f234\u202f567,89'),
                 ((1234567.891, '#,##0.00', 'de_CH'), '1\u2019234\u2019567.89'),
                 ((-0.5, '0.00 %'), '-50.00 %'), ((42, '00000'), '00042'), ((0.125, '0.##'), '0.12'),
                 ((0.135, '0.##'), '0.14'), ((0.125, '0.##', 'en', 'HALF_UP'), '0.13'), ((0.5, '#.##'), '.5'),
                 ((-1234.5, '#,##0.00;(#,##0.00)'), '(1,234.50)'), ((1234.5, '$#,##0.00'), '$1,234.50'),
                 (('12345678901234567.895', '#,##0.00'), '12,345,678,901,234,567.90'), ((0, '#,##0'), '0'),
                 ((-0.001, '0.00'), '0.00'), ((1e21, '#,##0'), '1,000,000,000,000,000,000,000'),
                 ((1234567.5, '#,##,##0.00'), '12,34,567.50'), ((-123456789, '#,##,##0', 'en-IN'), '-12,34,56,789'),
                 ((999, '#,##,##0'), '999'), ((1234567, '#,###,##0'), '1,234,567'), ((1234567, '00,00,000'), '12,34,567')]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(apply_function('formatNumber', args[0], list(args[1:])), expected)
        self.assertIsNone(apply_function('formatNumber', None, ['0.00']))
        for args, message in ((['#,##0.00', 'xx-YY'], 'unsupported locale'), (['abc'], 'pattern must look like'),
                              (['0.#0'], 'fraction digits'), ([''], 'needs a pattern')):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, message):
                apply_function('formatNumber', 1, args)
        with self.assertRaisesRegex(ValueError, 'received boolean'):
            apply_function('formatNumber', True, ['0'])

    def test_the_number_one_is_true_however_it_is_written(self):
        for value in (1, 1.0, Decimal('1.00'), '1', True):
            for name in ('boolean', 'strictBoolean'):
                with self.subTest(value=value, name=name): self.assertIs(apply_function(name, value, []), True)
        for value in (0, 0.0, Decimal('0.00')):
            for name in ('boolean', 'strictBoolean'):
                with self.subTest(value=value, name=name): self.assertIs(apply_function(name, value, []), False)
        self.assertIs(apply_function('boolean', 2.5, []), False)
        with self.assertRaisesRegex(ValueError, 'Cannot coerce'): apply_function('strictBoolean', 2.5, [])

    def test_parse_number_is_safe_and_exact(self):
        cases = [(('1.234,56', None, 'de-DE'), 1234.56), (('1,234.56',), 1234.56), ((' 42 ',), 42), (('(42)',), -42),
                 (('42-',), -42), (('1 234,5', None, 'fr'), 1234.5), (('1\u00a0234,5', None, 'sv'), 1234.5),
                 (('12345678901234567.89',), Decimal('12345678901234567.89')), (('1e3',), 1000.0), (('.5',), 0.5),
                 (('1.234,56', 0), 0), (('abc', -1), -1), (('',), None), ((None, 'n/a'), 'n/a'), ((True, 0), 0),
                 (('1,23,4.5',), None), ((7,), 7), ((Decimal('2.50'),), 2.5)]
        for args, expected in cases:
            with self.subTest(args=args):
                result = apply_function('parseNumber', args[0], list(args[1:]))
                self.assertEqual((result, type(result)), (expected, type(expected)))
        with self.assertRaisesRegex(ValueError, 'unsupported locale'):
            apply_function('parseNumber', '1', [None, 'tlh'])


class StringFunctionTests(unittest.TestCase):
    def test_regex_extract(self):
        self.assertEqual(run(r'regexExtract("Order PO-12345 shipped", "PO-(\\d+)", 1)'), '12345')
        self.assertEqual(run(r'regexExtract("Order PO-12345", "PO-\\d+")'), 'PO-12345')
        self.assertEqual(run(r'regexExtract("id=Ünïcode7", "id=(?<v>\\w+)", "v")'), 'Ünïcode7')
        self.assertIsNone(run(r'regexExtract("none", "\\d+")'))
        self.assertIsNone(run(r'regexExtract(null, "\\d+")'))
        self.assertEqual(run(r'regexExtract("a(b)", "a\\((\\w)?x?", 1)'), 'b')
        self.assertEqual(run(r'regexExtractAll("a1b22c333", "\\d+")'), ['1', '22', '333'])
        self.assertEqual(run(r'regexExtractAll("k1=v1;k2=v2", "(\\w+)=(\\w+)", 2)'), ['v1', 'v2'])
        self.assertEqual(run(r'regexExtractAll(null, "x")'), [])
        for args, message in ((['('], 'Invalid regexExtract pattern'), (['(a)', 2], 'group 2 does not exist'),
                              (['(a)', 'name'], "group 'name' does not exist"), ([''], 'needs a regular expression'),
                              (['a', True], 'group must be')):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, message):
                apply_function('regexExtract', 'a', args)

    def test_pattern_and_result_limits(self):
        with self.assertRaises(MappingExecutionLimit):
            apply_function('regexExtract', 'a', ['a' * 8193])
        self.assertEqual(len(apply_function('regexExtractAll', 'ab' * 50_000, ['a'])), 50_000)

    def test_case_conversions(self):
        cases = {'titleCase': [('hELLO wORLD', 'Hello World'), ("o'neil-smith", "O'neil-Smith"), ('élan vital', 'Élan Vital')],
                 'camelCase': [('customer_first name', 'customerFirstName'), ('XMLHttpRequest', 'xmlHttpRequest'),
                               ('Order-Line 2', 'orderLine2'), ('', '')],
                 'snakeCase': [('customerFirstName', 'customer_first_name'), ('XMLParser v2', 'xml_parser_v2'),
                               ('Straße Größe', 'straße_größe')],
                 'kebabCase': [('OrderLineItem', 'order-line-item'), ('  already-kebab  ', 'already-kebab')]}
        for name, pairs in cases.items():
            for value, expected in pairs:
                with self.subTest(name=name, value=value):
                    self.assertEqual(apply_function(name, value, []), expected)
            self.assertIsNone(apply_function(name, None, []))
        self.assertEqual(apply_function('snakeCase', 12.5, []), '12_5')

    def test_split_trim_strip_accents_and_truncate(self):
        self.assertEqual(run('splitTrim(" a , b ,, c ")'), ['a', 'b', 'c'])
        self.assertEqual(run('splitTrim("a; ;b", ";", true)'), ['a', '', 'b'])
        self.assertEqual(run('splitTrim(null)'), [])
        self.assertEqual(run('splitTrim("a||b", "||")'), ['a', 'b'])
        with self.assertRaisesRegex(ValueError, 'nonempty separator'):
            apply_function('splitTrim', 'a', [''])
        self.assertEqual(run('stripAccents("Crème Brûlée Straße Øre Łódź")'), 'Creme Brulee Strasse Ore Lodz')
        self.assertEqual(run('stripAccents("ﬁle №5")'), 'file No5')
        self.assertIsNone(run('stripAccents(null)'))
        self.assertEqual(run('truncate("Hello World", 8, "...")'), 'Hello...')
        self.assertEqual(run('truncate("Hello", 8, "...")'), 'Hello')
        self.assertEqual(run('truncate("Grüße", 3)'), 'Grü')
        self.assertEqual(run('truncate("abc", 0)'), '')
        with self.assertRaisesRegex(ValueError, 'suffix is longer'):
            apply_function('truncate', 'abcdef', [2, '...'])


class ConditionalAndCollectionTests(unittest.TestCase):
    def test_switch_case_is_lazy_and_matches_by_json_identity(self):
        self.assertEqual(run('switchCase("B", "A", "Alpha", "B", "Bravo", "Other")'), 'Bravo')
        self.assertEqual(run('switchCase("Z", "A", "Alpha", "Other")'), 'Other')
        self.assertIsNone(run('switchCase("Z", "A", "Alpha")'))
        self.assertEqual(run('switchCase(1.0, 1, "one", "other")'), 'one')
        self.assertEqual(run('switchCase("1", 1, "one", "other")'), 'other')
        # Unselected branches are not evaluated, like ifThenElse.
        self.assertEqual(run('switchCase("A", "A", "ok", requireLookup("x", "missing"))'), 'ok')
        self.assertEqual(apply_function('switchCase', 'B', ['A', 1, 'B', 2]), 2)
        with self.assertRaisesRegex(ValueError, 'match/result pairs'):
            run('switchCase("A")')

    def test_null_if_and_is_blank(self):
        self.assertIsNone(run('nullIf("N/A", "N/A", "")'))
        self.assertIsNone(run('nullIf("", "N/A", "")'))
        self.assertEqual(run('nullIf("ACME", "N/A")'), 'ACME')
        self.assertEqual(run('nullIf(0, false)'), 0)
        self.assertEqual(execute({}, [{'target': 'r', 'source': 'nullIf("N/A", "N/A")'}]), {})
        for value, expected in (('   ', True), ('\t', True), ('x', False), (0, False), (False, False), ([], True),
                                ({}, True), (None, True), (['\u00a0'], False)):
            with self.subTest(value=value):
                self.assertIs(apply_function('isBlank', value, []), expected)

    def test_order_by_multiple_keys(self):
        rows = [{'r': 'W', 'a': 5}, {'r': 'E', 'a': 2.5}, {'r': 'W', 'a': None}, {'r': 'E', 'a': 7}, {'r': None, 'a': 1}]
        ordered = run('orderBy(${input.rows}, ["r", "a desc"])', {'input': {'rows': rows}})
        self.assertEqual(ordered, [rows[3], rows[1], rows[0], rows[2], rows[4]])
        self.assertEqual(run('orderBy(${input.rows}, "a DESC")', {'input': {'rows': rows}}),
                         [rows[3], rows[0], rows[1], rows[4], rows[2]])
        self.assertEqual(run('orderBy([], ["a"])'), [])
        nested = [{'c': {'n': 'b'}}, {'c': {'n': 'a'}}]
        self.assertEqual(apply_function('orderBy', nested, [['c.n']]), nested[::-1])
        for rows, keys, message in (([{'a': 1}, {'a': 'x'}], ['a'], 'expected number, received text'),
                                    ([{'a': True}], ['a'], 'must be a number or text'), ([1], ['a'], 'expected an object'),
                                    ([], [], 'between 1 and 16'), ([], ['a sideways'], 'keys must be text')):
            with self.subTest(keys=keys), self.assertRaisesRegex(ValueError, message):
                apply_function('orderBy', rows, [keys])

    def test_zip_and_field_aggregates(self):
        self.assertEqual(run('zip(["a", "b", "c"], [1, 2])'), [['a', 1], ['b', 2]])
        self.assertEqual(run('zip(null, [1])'), [])
        doc = {'input': {'rows': ROWS}}
        self.assertEqual(run('minBy(${input.rows}, "amount")', doc), ROWS[1])
        self.assertEqual(run('maxBy(${input.rows}, "amount")', doc), ROWS[3])
        self.assertEqual(run('maxBy(${input.rows}, "name")', doc), ROWS[3])
        self.assertIsNone(run('minBy([], "amount")'))
        self.assertAlmostEqual(run('averageBy(${input.rows}, "amount")', doc), 14.5 / 3)
        self.assertEqual(run('averageBy(${input.rows}, "amount")', {'input': {'rows': [{'amount': 0.1}, {'amount': 0.2}]}}), 0.15)
        exact = run('averageBy(${input.rows}, "amount")', {'input': {'rows': [{'amount': Decimal('0.1000000000000000001')}]}})
        self.assertEqual(exact, Decimal('0.1000000000000000001'))
        self.assertIsNone(run('averageBy([{"amount": null}], "amount")'))
        self.assertEqual(run('countBy(${input.rows}, "region")', doc), {'W': 2, 'E': 2})
        self.assertEqual(run('countBy([{"s": true}, {"s": true}, {}], "s")'), {'true': 2})
        for name, rows, message in (('averageBy', [{'amount': '5'}], 'must be a number'),
                                    ('minBy', [{'amount': 1}, {'amount': 'x'}], 'expected number'),
                                    ('countBy', [{'amount': [1]}], 'must be a scalar'),
                                    # One text value is a one-item sequence (a single XML occurrence), not an array of records.
                                    ('maxBy', 'nope', 'record 1: expected an object')):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                apply_function(name, rows, ['amount'])

    def test_hmac(self):
        self.assertEqual(run('hmac("message", "secret")'),
                         '8b5f48702995c1598c573db1e21866a9b825d4a794d169d7060a03605796360b')
        self.assertEqual(run('hmac("message", "secret", "sha512", "base64")')[:12], 'G7pYfHMO7box')
        self.assertEqual(run('hmac("Grüße", "clé", "sha1")'), apply_function('hmac', 'Grüße', ['clé', 'SHA-1']))
        for args, message in (([''], 'nonempty secret'), (['k', 'md5'], 'algorithm must be'), (['k', 'sha256', 'raw'], 'output must be')):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, message):
                apply_function('hmac', 'v', args)


class IntegrationTests(unittest.TestCase):
    NEW = ('regexExtract', 'regexExtractAll', 'titleCase', 'camelCase', 'snakeCase', 'kebabCase', 'splitTrim',
           'stripAccents', 'truncate', 'convertTimeZone', 'toEpoch', 'fromEpoch', 'addBusinessDays',
           'businessDaysBetween', 'isoWeek', 'dayOfWeek', 'lastDayOfMonth', 'isDate', 'roundDecimal', 'formatNumber',
           'parseNumber', 'switchCase', 'nullIf', 'isBlank', 'orderBy', 'zip', 'minBy', 'maxBy', 'averageBy',
           'countBy', 'hmac')

    def test_validation_accepts_new_functions_in_studio_and_standalone_export_validator(self):
        rules = [{'target': name, 'source': f'{name}(${{input.v}})'} for name in self.NEW]
        rules.append({'target': 'piped', 'source': '${input.v}', 'functions': [{'name': 'titleCase'}, 'trim']})
        self.assertEqual(validate_mapping_rules(rules), [])
        self.assertEqual(validate_mapping_rules([{'target': 'x', 'source': 'noSuchFunction(1)'}]),
                         ['x: unsupported mapper function noSuchFunction'])
        # raw_python validates exports with a standalone copy of mapper.py.
        spec = importlib.util.spec_from_file_location('_standalone_mapper', Path(__file__).parents[1] / 'app' / 'mapper.py')
        standalone = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(standalone)
        self.assertEqual(standalone.validate_mapping_rules(rules), [])

    def test_catalog_examples_and_xslt_support_list_match_the_engine(self):
        root = Path(__file__).parents[2] / 'frontend' / 'src'
        catalog = (root / 'mapper-functions.ts').read_text(encoding='utf-8')
        examples = json.loads((root / 'mapper-function-examples.json').read_text(encoding='utf-8'))
        for name in self.NEW:
            self.assertIn(f'"{name}", "{name}(', catalog)
            self.assertIn(name, examples)
        block = re.search(r'xsltBindingFunctions = new Set\(\[(.*?)\]\)', catalog, re.S)[1]
        frontend = {name.lower() for name in re.findall(r'"([\w-]+)"', block)}
        from app.mapper_binding import FUNCTIONS
        from app.mapper_document_xslt import NAMES
        backend = {name.lower() for name in FUNCTIONS} | NAMES | {
            'indexby', 'sumby', 'filterby', 'partitionby', 'sortby', 'pluck', 'partitionrequired', 'decimalmath'}
        self.assertEqual(frontend, backend)

    def test_generated_binding_names_unsupported_functions(self):
        from app.mapper_binding import generate_binding
        with self.assertRaisesRegex(ValueError, r'out\.v: formatNumber\(\) is not available in generated XSLT bindings'):
            generate_binding([{'target': 'out.v', 'source': 'formatNumber(${input.amount}, "0.00")'}])
        with self.assertRaisesRegex(ValueError, 'unsupported binding function'):
            generate_binding([{'target': 'out.v', 'source': '${input.amount}', 'functions': ['titleCase']}])

    def test_engine_export_links_the_extension_library(self):
        from app.raw_python import _engine_module_files
        project = {'tasks': [{'activities': [{'type': 'mapper', 'config': {}}], 'groups': []}]}
        files = _engine_module_files(project, Path(__file__).parents[1] / 'app')
        self.assertIn('application/engine/mapper_library.py', files)
        self.assertIn('application/engine/json_exact.py', files)

    def test_regex_functions_declare_the_regex_dependency(self):
        from app.raw_python import raw_python_requirements
        project = parity.PythonMapperParityTests.project(None, [{'target': 'x', 'source': 'regexExtract(${input.v}, "a")'}])
        checks, _ = raw_python_requirements(project)
        self.assertIn('Bounded text patterns', [check['name'] for check in checks])

    def test_large_inputs_stay_linear(self):
        import time
        rows = [{'id': i, 'region': f'R{i % 7}', 'amount': i * 1.5, 'lines': [{'q': 1}]} for i in range(100_000)]
        options = {'maxIterations': 10_000_000, 'maxExecutionMs': 120_000}
        started = time.perf_counter()
        output = execute({'input': {'rows': rows}}, [
            {'target': 'sorted', 'source': 'orderBy(${input.rows}, ["region", "amount desc"])'},
            {'target': 'counts', 'source': 'countBy(${input.rows}, "region")'},
            {'target': 'average', 'source': 'averageBy(${input.rows}, "amount")'}], options)
        elapsed = time.perf_counter() - started
        self.assertEqual(len(output['sorted']), 100_000)
        self.assertEqual(output['sorted'][0]['region'], 'R0')
        self.assertEqual(sum(output['counts'].values()), 100_000)
        self.assertAlmostEqual(output['average'], 74999.25)
        self.assertIsNot(output['sorted'][0], rows[0])  # outputs never alias the source document
        self.assertLess(elapsed, 30)


class ExportParityTests(unittest.TestCase):
    project = parity.PythonMapperParityTests.project
    exported_result = parity.PythonMapperParityTests.exported_result
    assert_exports = parity.PythonMapperParityTests.assert_exports
    assert_studio = parity.PythonMapperParityTests.assert_studio

    def test_new_functions_and_exact_numbers_match_in_studio_and_exported_engine(self):
        sample = {'qty': 2, 'flag': True, 'amount': 1234567.891, 'code': 'R', 'name': 'hELLO wORLD',
                  'rows': [{'r': 'W', 'a': 5}, {'r': 'E', 'a': 2}, {'r': 'E', 'a': 7}]}
        expressions = {
            'exact': 'string(multiply(${input.qty}, 1.123456789012345678901))',
            'leading': '007',
            'hundred': 'number("100")',
            'flag': 'string(${input.flag})',
            'average': 'average([0.1, 0.2, 0.3])',
            'formatted': 'formatNumber(${input.amount}, "#,##0.00", "de-DE")',
            'rounded': 'roundDecimal(2.675, 2)',
            'parsed': 'parseNumber("(1.234,50)", 0, "de")',
            'switch': 'switchCase(${input.code}, "A", "Approved", "R", "Rejected", "Other")',
            'date': 'formatDate("2026-01-15T10:00:00Z", "dd MMM yyyy HH:mm XXX", "+05:30")',
            'parsedDate': 'parseDate("15/01/2026 14:05", "dd/MM/yyyy HH:mm")',
            'business': 'addBusinessDays("2026-12-24", 2, ["2026-12-25"])',
            'ordered': 'orderBy(${input.rows}, ["r", "a desc"])',
            'counts': 'countBy(${input.rows}, "r")',
            'title': 'titleCase(${input.name})',
            'extracted': r'regexExtract("PO-77 shipped", "PO-(\\d+)", 1)',
        }
        expected = {'exact': '2.246913578024691357802', 'leading': '007', 'hundred': 100, 'flag': 'true', 'average': 0.2,
                    'formatted': '1.234.567,89', 'rounded': 2.68, 'parsed': -1234.5, 'switch': 'Rejected',
                    'date': '15 Jan 2026 15:30 +05:30', 'parsedDate': '2026-01-15T14:05:00+00:00',
                    'business': '2026-12-29',
                    'ordered': [{'r': 'E', 'a': 7}, {'r': 'E', 'a': 2}, {'r': 'W', 'a': 5}],
                    'counts': {'W': 1, 'E': 2}, 'title': 'Hello World', 'extracted': '77'}
        mappings = [{'target': key, 'source': value} for key, value in expressions.items()]
        project = self.project(mappings, {'result': '${last}',
                                          'result.inputTitle': 'titleCase(${input.name})'})
        result = {**expected, 'inputTitle': 'Hello World'}
        self.assert_studio(project, sample, result)
        self.assert_exports(project, sample, result, test_zip=True)


if __name__ == '__main__':
    unittest.main()
