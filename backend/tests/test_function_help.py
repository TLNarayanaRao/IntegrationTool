"""The function help and its live box tell what the mapping engine really does."""
import json
import math
import unittest
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from app.function_trial import describe, explain, xpath_trial
from app.main import app
from app.mapper import execute
from app.mapper_xml import parse_xml, xpath_function_palette, xpath_value

SOURCE = Path(__file__).parents[2] / 'frontend' / 'src'
HELP = json.loads((SOURCE / 'function-help.json').read_text(encoding='utf-8'))
SAMPLES = json.loads((SOURCE / 'mapper-function-examples.json').read_text(encoding='utf-8'))
LANGUAGE = '<a xml:lang="en-US"><b c="1"><d/></b><e xml:lang="de"/></a>'


class XPathTrialTests(unittest.TestCase):
    def result(self, expression, version='2.0', **options):
        return xpath_trial(version, expression, **options)['result']

    def test_every_example_gives_the_shown_result(self):
        root = parse_xml(HELP['xml'])
        for version, functions in HELP['xpath'].items():
            for key, details in functions.items():
                for case in details['cases']:
                    with self.subTest(version=version, expression=case['expression']):
                        if case['kind'] == 'error':
                            with self.assertRaises(ValueError) as caught:
                                xpath_value(root, case['expression'], version, {}, properties=HELP['properties'])
                            self.assertEqual(explain(caught.exception), case['result'])
                        else:
                            found = describe(xpath_value(root, case['expression'], version, {}, properties=HELP['properties']), indent=None)
                            self.assertEqual((found['result'], found['kind']), (case['result'], case['kind']))

    def test_the_question_that_started_this(self):
        self.assertEqual([self.result(f"compare('{left}', '{right}')") for left, right in ('AA', 'AB', 'BA')], ['0', '-1', '1'])

    def test_empty_text_and_no_value_are_told_apart(self):
        self.assertEqual(xpath_trial('2.0', "substring('A', 9)")['kind'], 'text')
        self.assertEqual(xpath_trial('2.0', "compare((), 'A')")['kind'], 'empty')

    def test_numbers_json_cannot_hold_are_shown_and_explained(self):
        for expression, shown in (("number('abc')", 'NaN'), ("xs:double('INF')", 'INF'), ("xs:double('-INF')", '-INF')):
            answer = xpath_trial('2.0', expression)
            self.assertEqual(answer['result'], shown)
            self.assertIn('stops with an error', answer['note'])
        self.assertEqual(json.loads(self.result("(number('x'), 1)")), ['NaN', 1])

    def test_errors_are_in_plain_words(self):
        for expression, words in (("compare('A', 5)", 'wrong type'), ("compare('A'", 'not complete'), ('exactly-one(())', 'exactly one'),
                                  ("matches('a', '[')", 'not a valid regular expression'), ('nothing(1)', ''), ('1 div 0', 'divides by zero')):
            with self.subTest(expression=expression), self.assertRaises(ValueError) as caught:
                xpath_trial('2.0', expression)
            self.assertIn(words, str(caught.exception))
            self.assertNotIn("<class '", str(caught.exception))

    def test_bad_requests_say_what_is_wrong(self):
        for arguments, words in ((('3.0', '1'), 'Choose XPath'), (('2.0', ' '), 'Enter an expression'), (('2.0', None), 'Enter an expression'),
                                 (('2.0', '1', '<a>'), 'sample XML is not valid'), (('2.0', '1', 5), 'must be text'),
                                 (('2.0', '1', '<a>' + 'x' * 300000 + '</a>'), '256 KB'), (('2.0', '1', '', []), 'must be an object')):
            with self.subTest(arguments=str(arguments)[:60]), self.assertRaisesRegex(ValueError, words):
                xpath_trial(*arguments)

    def test_the_sample_xml_and_properties_are_used(self):
        self.assertEqual(self.result('sum(/a/b)', xml='<a><b>2</b><b>3</b></a>'), '5.0')
        self.assertEqual(self.result("project:getMinaProperty('x')", properties={'x': 7}), '7')
        self.assertEqual(self.result('count(/*)', xml='  '), '1')

    def test_files_and_other_documents_stay_out_of_reach(self):
        for expression in ("doc('file:///secret')", "collection('x')", 'count(1 to 9)'):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                xpath_trial('2.0', expression)
        with self.assertRaisesRegex(ValueError, 'DTD'):
            xpath_trial('2.0', '/a', '<!DOCTYPE a [<!ENTITY e SYSTEM "file:///secret">]><a>&e;</a>')

    def test_the_service_answers_and_reports_errors(self):
        client = TestClient(app)
        answer = client.post('/api/mapper/xpath/trial', json={'version': '2.0', 'expression': "compare('A','A')"})
        self.assertEqual((answer.status_code, answer.json()['result'], answer.json()['kind']), (200, '0', 'number'))
        for body in ({}, {'version': '2.0', 'expression': 'compare('}, {'version': '2.0', 'expression': ['a']}, {'version': [], 'expression': '1'}):
            answer = client.post('/api/mapper/xpath/trial', json=body)
            self.assertEqual(answer.status_code, 400, body)
            self.assertIsInstance(answer.json()['detail'], str)


class BuiltInHelpTests(unittest.TestCase):
    def run_case(self, name, case):
        source = f'{name}({", ".join("${input[" + str(index + 1) + "]}" for index in range(len(case["args"])))})'
        return execute({'input': case['args']}, [{'target': 'result', 'source': source}],
                       {'nullPolicy': 'keep', 'lookupTables': SAMPLES[name].get('lookupTables') or {}})['result']

    def test_every_example_gives_the_shown_result(self):
        for name, details in HELP['builtin'].items():
            for case in details['cases']:
                with self.subTest(function=name, args=case['args']):
                    if 'error' in case:
                        with self.assertRaises((ValueError, ArithmeticError)) as caught: self.run_case(name, case)
                        self.assertEqual(str(caught.exception).removeprefix('result: '), case['error'])
                    else: self.assertEqual(self.run_case(name, case), case['result'])

    def test_the_live_box_request_gives_the_same_answer_as_the_example(self):
        client = TestClient(app)
        for name in ('compare', 'concat', 'lookupTable', 'filterBy', 'divide', 'isDate', 'switchCase'):
            for case in HELP['builtin'][name]['cases']:
                source = f'{name}({", ".join("${input[" + str(index + 1) + "]}" for index in range(len(case["args"])))})'
                answer = client.post('/api/mapper/test', json={
                    'inputJson': json.dumps(case['args']), 'mappings': [{'target': 'result', 'source': source}],
                    'options': {'nullPolicy': 'keep', 'lookupTables': SAMPLES[name].get('lookupTables') or {}}})
                with self.subTest(function=name, args=case['args']):
                    if 'error' in case: self.assertEqual(answer.status_code, 400)
                    else: self.assertEqual(answer.json()['output'].get('result'), case['result'])


class XPathEngineFixTests(unittest.TestCase):
    def value(self, expression, xml='<a/>', version='2.0', **options):
        return xpath_value(parse_xml(xml), expression, version, {}, **options)

    def test_calculated_decimals_are_numbers(self):
        for expression, expected in (('round(3.6)', 4), ('floor(-3.2)', -4), ('avg((1, 2))', 1.5), ("xs:decimal('12.50')", 12.5), ('10 div 4', 2.5),
                                     ("seconds-from-duration(xs:duration('PT90.5S'))", 30.5)):
            found = self.value(expression)
            self.assertEqual(found, expected, expression)
            self.assertNotIsInstance(found, str, expression)

    def test_decimals_keep_every_digit(self):
        self.assertEqual(self.value("xs:decimal('12345678901234567890.123')"), Decimal('12345678901234567890.123'))
        self.assertEqual(self.value("xs:decimal(replace('1x2345678901234567890.123', 'x', ''))"), Decimal('12345678901234567890.123'))
        self.assertEqual(self.value('(1.5, 2.0)'), [1.5, 2])

    def test_the_clock_is_utc_on_every_computer(self):
        self.assertEqual(self.value('implicit-timezone()'), 'PT0S')
        for name in ('current-date', 'current-time', 'current-dateTime'): self.assertRegex(self.value(f'{name}()'), r'(Z|\+00:00)$')
        self.assertEqual(self.value("adjust-dateTime-to-timezone(xs:dateTime('2026-01-01T20:00:00-05:00'))"), '2026-01-02T01:00:00Z')
        self.assertIs(self.value("xs:dateTime('2026-01-01T00:00:00') = xs:dateTime('2026-01-01T00:00:00Z')"), True)
        self.assertIs(self.value("ext:trim('x') = 'x' and implicit-timezone() = xs:dayTimeDuration('PT0S')"), True)

    def test_the_language_of_a_node_comes_from_the_elements_around_it(self):
        for path, language, expected in (('/a/b', 'en', True), ('/a/b/d', 'en-us', True), ('/a/e', 'en', False), ('/a/e', 'DE', True), ('/a/b', 'e', False), ('/a/b', '', False)):
            self.assertIs(self.value(f"lang('{language}', {path})", LANGUAGE), expected, (path, language))
        self.assertIs(self.value("lang('en', /a)", '<a/>'), False)
        self.assertEqual(self.value("/a/*[lang('de')]/name()", LANGUAGE), ['e'])

    def test_a_length_that_is_no_number_gives_empty_text(self):
        for version in ('1.0', '2.0'):
            self.assertEqual(self.value("ext:left('ABC', number('x'))", version=version), '')
            self.assertEqual(self.value("ext:right('ABC', number('x'))", version=version), '')
            self.assertEqual(self.value("ext:right('ABC', 2.9)", version=version), 'BC')
        self.assertEqual(self.value("ext:left('ABC', xs:double('INF'))"), 'ABC')

    def test_text_that_cannot_be_decoded_is_named(self):
        for name, value in (('hex-to-base64', 'XYZ'), ('hex-to-base64', '1'), ('base64-to-hex', '@@'), ('base64-to-hex', 'A')):
            with self.assertRaisesRegex(ValueError, name): self.value(f"ext:{name}('{value}')")

    def test_every_function_has_a_signature_that_fits_its_inputs(self):
        for version in ('1.0', '2.0'):
            for entry in xpath_function_palette(version):
                with self.subTest(version=version, name=entry['name']):
                    self.assertRegex(entry['signature'], r'^function\(.*\) as \S+$')
                    self.assertFalse([label for label in entry['args'] if label.startswith('argument ')])


if __name__ == '__main__':
    unittest.main()
