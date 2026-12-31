"""Edges of the engine fixes: exact numbers, comments, cookies, schemas and pipeline settings."""
import unittest
from decimal import Decimal
from xml.etree import ElementTree

from app import cicd_export, http_contracts, http_messages, integration_toolkit as toolkit, mapper, mapper_xml, mypyunit, rest_contract
from app.faults import MinaFault
from app.json_exact import loads_exact, same_numbers

XSD = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">%s</xs:schema>'


class Numbers(unittest.TestCase):
    def test_equal_numbers_have_one_form(self):
        for values in ((10, 10.0, Decimal('10.00'), Decimal('1E+1')), (0, 0.0, -0.0, Decimal('0.00')), (2.5, Decimal('2.50')), (1e20, 10 ** 20)):
            with self.subTest(values):
                self.assertEqual(len({repr(same_numbers(value)) for value in values}), 1)

    def test_other_values_stay_different(self):
        self.assertIs(same_numbers(True), True)
        self.assertEqual(same_numbers({'a': [1.0, '1', None, False]}), {'a': [1, '1', None, False]})
        self.assertNotEqual(same_numbers(Decimal('98765432109876543.21')), same_numbers(Decimal('98765432109876543.22')))

    def test_numbers_without_a_value(self):
        for value in (float('nan'), float('inf'), Decimal('NaN')):
            with self.subTest(value):
                self.assertIsInstance(same_numbers(value), str)

    def test_a_huge_exponent_is_not_written_out(self):
        self.assertIsInstance(same_numbers(Decimal('1E+100000')), Decimal)

    def test_json_that_cannot_be_read(self):
        for text in ('[' * 200_000, b'[' * 200_000):
            with self.subTest(type(text)), self.assertRaises(ValueError):
                loads_exact(text)
        for text in ('[1e999]', '[NaN]', '[-1e999]'):
            with self.subTest(text), self.assertRaises(ValueError):
                http_contracts.parse_json(text)
        self.assertEqual(http_contracts.parse_json('[1.5, 98765432109876543.21]'), [1.5, Decimal('98765432109876543.21')])


class XPathNumbers(unittest.TestCase):
    def text(self, expression, version='1.0', **variables):
        return mapper_xml.xpath_value(mapper_xml.parse_xml('<a/>'), expression, version, '{}', variables=variables)

    def test_text_of_a_number(self):
        for value, expected in ((3.0, '3'), (-2.5, '-2.5'), (1e20, '1' + '0' * 20), (0.0000001, '0.0000001'), (float('nan'), 'NaN'),
                                (float('-inf'), '-Infinity'), (True, 'true'), (7, '7'), (None, '')):
            with self.subTest(value):
                self.assertEqual(mapper_xml._xpath_string(value), expected)

    def test_a_long_amount_keeps_its_digits_in_xpath_2(self):
        self.assertEqual(self.text('string($x)', '2.0', x=Decimal('98765432109876543.21')), '98765432109876543.21')
        self.assertTrue(self.text('matches(string($x), "21$")', '2.0', x=Decimal('98765432109876543.21')))

    def test_a_long_amount_in_a_version_2_stylesheet(self):
        sheet = ('<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="2.0"><xsl:param name="p"/>'
                 '<xsl:template match="/"><o><xsl:value-of select="$p"/></o></xsl:template></xsl:stylesheet>')
        result = mapper_xml.transform_xml(mapper_xml.parse_xml('<a/>'), sheet, variables={'p': Decimal('98765432109876543.21')})
        self.assertEqual(result.text, '98765432109876543.21')


class Schedules(unittest.TestCase):
    def test_comments_and_separators(self):
        text = 'Mon 08:00-09:00; Tue 08:00-09:00 # a; b, c\n# only; a comment\r\nWed 08:00-09:00'
        self.assertEqual([window[3] for window in toolkit.parse_windows(text)], ['Mon 08:00-09:00', 'Tue 08:00-09:00', 'Wed 08:00-09:00'])
        self.assertEqual(sorted(day.day for day in toolkit.parse_holidays('2026-01-01 New Year, 2026-01-06; 2026-01-07 # x, y')), [1, 6, 7])

    def test_the_line_of_a_wrong_window(self):
        with self.assertRaises(MinaFault) as raised:
            toolkit.parse_windows('Mon 08:00-09:00; Tue 08:00-09:00\nnonsense')
        self.assertIn('line 2', str(raised.exception))

    def test_a_normal_window_still_closes(self):
        result = toolkit.schedule_window({'windows': 'Mon-Fri 08:00-18:00', 'timezone': 'UTC', 'at': '2026-01-05T10:00:00Z'})
        self.assertEqual((result['nextClose'], result['secondsUntilClose']), ('2026-01-05T18:00:00+00:00', 28800))

    def test_times_before_1970(self):
        self.assertTrue(toolkit.schedule_window({'windows': 'Daily 00:00-24:00', 'timezone': 'UTC', 'at': '-86400'})['at'].startswith('1969-12-31'))


class Templates(unittest.TestCase):
    def render(self, template, data, **config):
        return toolkit.render_template({'template': template, 'data': data, **config}, None)['text']

    def test_a_missing_value_without_a_default_still_fails(self):
        with self.assertRaises(MinaFault):
            self.render('{{n|upper}}', {})
        self.assertEqual(self.render('[{{n|upper}}]', {}, missingValues='empty'), '[]')

    def test_filters_after_a_default(self):
        self.assertEqual(self.render('{{n|trim|default:"none"|upper}}', {'n': ' '}), 'NONE')
        self.assertEqual(self.render('{{n|default:"none"}}', {'n': 0}), '0')

    def test_an_unreasonable_number_of_decimals(self):
        with self.assertRaises(MinaFault):
            self.render('{{n|number:999999}}', {'n': 1})

    def test_filter_lists(self):
        for text, expected in (('x in [US, CA]', ['US', 'CA']), ("x in 'a,b' , \"c\"", ['a,b', 'c']), ('x in 1, true, null', [1, True, None])):
            with self.subTest(text):
                self.assertEqual(toolkit.parse_filters(text)[0][2], expected)


class Schemas(unittest.TestCase):
    def fields(self, schema):
        return {row['path']: row for row in mapper.flatten_schema(schema)}

    def test_all_of_with_references(self):
        schema = {'$defs': {'Party': {'type': 'object', 'required': ['id'], 'properties': {'id': {'type': 'string'}, 'parent': {'$ref': '#/$defs/Party'}}}},
                  'type': 'object', 'properties': {'buyer': {'allOf': [{'$ref': '#/$defs/Party'}, {'properties': {'vat': {'type': 'string'}}}]}}}
        rows = self.fields(schema)
        self.assertLessEqual({'buyer.id', 'buyer.vat', 'buyer.parent'}, set(rows))
        self.assertTrue(rows['buyer.id']['required'])
        self.assertFalse(rows['buyer.vat']['required'])

    def test_null_in_a_schema_is_tolerated(self):
        self.assertEqual(list(self.fields({'type': 'object', 'required': None, 'properties': {'a': {'type': 'string'}}})), ['a'])
        self.assertEqual(self.fields({'type': 'object', 'properties': None}), {})

    def test_a_nullable_object_keeps_its_fields(self):
        self.assertEqual(list(self.fields({'type': ['object', 'null'], 'properties': {'o': {'type': ['object', 'null'], 'properties': {'a': {}}}}})), ['o.a'])

    def test_a_named_type_with_text_and_attributes(self):
        rows = self.fields(XSD % ('<xs:element name="o" type="Amount"/><xs:complexType name="Amount"><xs:simpleContent><xs:extension base="xs:decimal">'
                                  '<xs:attribute name="cur" use="required"/></xs:extension></xs:simpleContent></xs:complexType>'))
        self.assertEqual({path: row['type'] for path, row in rows.items()}, {'o.#text': 'number', 'o.@cur': 'string'})

    def test_a_sample_document_is_still_a_sample(self):
        self.assertEqual(list(self.fields({'type': 'invoice', 'items': [{'sku': 1}]})), ['type', 'items.sku'])


class Xml(unittest.TestCase):
    def test_names_and_attributes(self):
        root = ElementTree.fromstring(mapper._render_xml({'first name': {'@xml:lang': 'en', '#text': 'x'}, 'a:b': 1}))
        self.assertEqual([child.tag for child in root], ['first_name', 'a_b'])
        self.assertEqual(root[0].attrib, {'{http://www.w3.org/XML/1998/namespace}lang': 'en'})

    def test_a_character_xml_cannot_hold_is_named(self):
        with self.assertRaisesRegex(ValueError, r'U\+000B'):
            mapper._render_xml({'a': 'x\x0by'})


class Requests(unittest.TestCase):
    def test_cookies(self):
        for header, expected in (('a=1; b="x y"; c', {'a': '1', 'b': 'x y'}), (r'a="q\"r\073"', {'a': 'q"r;'}), (['a=1', 'b=2'], {'a': '1', 'b': '2'}),
                                 ('{"json":1}=x; b=2', {'{"json":1}': 'x', 'b': '2'}), (None, {}), ('t=YWJj==; b="2', {'t': 'YWJj==', 'b': '"2'})):
            with self.subTest(header):
                self.assertEqual(rest_contract.cookie_values(header), expected)

    def test_a_long_cookie_header_is_quick(self):
        self.assertLess(len(rest_contract.cookie_values('a="' + '\\' * 20_000)), 2)

    def test_a_soap_message_that_only_mentions_a_dtd(self):
        self.assertIsNotNone(http_messages._soap_root('<a><![CDATA[<!DOCTYPE x>]]></a>'))
        for text in ('<!DOCTYPE a><a/>', '<!DOCTYPE a><a/>'.encode('utf-16')):
            with self.subTest(type(text)):
                self.assertIsNone(http_messages._soap_root(text))


class PipelineSettings(unittest.TestCase):
    CONFIG = {'path': 'prod.yaml', 'name': 'prod', 'profile': 'prod', 'deploy': {'target': 'linux'}}

    def test_a_blank_log_folder_means_the_default(self):
        document = {'properties': {'prod': [{'key': 'runtime.logDirectory', 'value': ''}, {'key': 'flag', 'value': False}]}}
        cicd_export.apply_environment(document, {**self.CONFIG, 'fail_on_empty_properties': True})
        with self.assertRaises(cicd_export.CicdError):
            cicd_export.apply_environment(document, {**self.CONFIG, 'required_properties': ['runtime.logDirectory']})

    def test_a_blank_property_still_fails(self):
        for value in ('', ' ', None):
            with self.subTest(value), self.assertRaises(cicd_export.CicdError):
                cicd_export.apply_environment({'properties': {'prod': [{'key': 'host', 'value': value}]}}, {**self.CONFIG, 'fail_on_empty_properties': True})

    def test_a_name_cannot_end_with_a_new_line(self):
        self.assertIsNone(cicd_export._ENV_NAME.match('prod\n'))
        self.assertIsNone(cicd_export._VERSION.match('1.0\n'))


class Assertions(unittest.TestCase):
    def test_contains_and_equals_treat_numbers_alike(self):
        self.assertTrue(mypyunit.assert_value({'a': [1.0, 2]}, {'path': '/a', 'contains': 1}))
        self.assertTrue(mypyunit.assert_value({'a': [1.0, 2]}, {'path': '/a', 'equals': [1, 2.0]}))
        self.assertFalse(mypyunit.assert_value({'a': True}, {'path': '/a', 'equals': 1}))
        self.assertTrue(mypyunit.assert_value({'a': Decimal('10.00')}, {'path': '/a', 'type': 'integer'}))


if __name__ == '__main__':
    unittest.main()
