"""Parse and render activities report every error of their input at once."""
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from lxml import etree

from app.data_formats import execute_format
from app.debugger import DebugManager
from app.faults import MinaFault
from app.input_report import LIMIT, SHOWN, JsonReader, XmlReader
from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime

ORDER_JSON = json.dumps({
    'type': 'object', 'required': ['id', 'name'], 'additionalProperties': False,
    'properties': {'id': {'type': 'integer'}, 'name': {'type': 'string'}, 'qty': {'type': 'number', 'minimum': 1},
                   'items': {'type': 'array', 'items': {'oneOf': [
                       {'type': 'object', 'required': ['sku'], 'properties': {'sku': {'type': 'string'}}}, {'type': 'string'}]}}}})
ORDER_XSD = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="order"><xs:complexType><xs:sequence>
<xs:element name="id" type="xs:int"/><xs:element name="note" type="xs:string" minOccurs="0"/><xs:element name="date" type="xs:date"/>
<xs:element name="item" maxOccurs="unbounded"><xs:complexType><xs:sequence><xs:element name="sku" type="xs:string"/>
<xs:element name="qty" type="xs:int"/></xs:sequence><xs:attribute name="unit" use="required"/></xs:complexType></xs:element>
<xs:element name="total" type="xs:decimal"/></xs:sequence></xs:complexType></xs:element></xs:schema>'''
ROWS_XSD = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="records"><xs:complexType><xs:sequence>
<xs:element name="record" maxOccurs="unbounded"><xs:complexType><xs:sequence><xs:element name="a" type="xs:string"/>
<xs:element name="d" type="xs:date"/></xs:sequence></xs:complexType></xs:element></xs:sequence></xs:complexType></xs:element></xs:schema>'''


class Report(unittest.TestCase):
    maxDiff = None

    def fault(self, kind, operation, payload, **config):
        with self.assertRaises(MinaFault) as caught:
            execute_format(kind, operation, config, payload)
        return caught.exception

    def check(self, fault, fault_type, *parts):
        """Exactly these errors, in this order; each part is contained in its error."""
        errors = fault.details['errors']
        self.assertEqual(fault.fault_type, fault_type)
        self.assertEqual(len(errors), len(parts), errors)
        for error, part in zip(errors, parts):
            self.assertIn(part, error)
        self.assertEqual(fault.details['errorCount'], len(errors))
        for number, error in enumerate(errors, 1):
            self.assertIn(f'\n{number}. {error}' if len(errors) > 1 else error, str(fault))


class ParseJson(Report):
    def test_every_syntax_error(self):
        text = ('{\n  "id": 01,\n  name: \'Anna\',\n  "qty": 0\n  "items": [{"sku": 5}, NaN, 7,],\n  "extra": True,\n'
                '  "note": "open,\n  "x" 1, // c\n  "path": "C:\\data",\n}')
        self.check(self.fault('json', 'parse', text), 'JSONParserException',
                   'Line 2, column 9: "01" is not a valid JSON number', 'Line 3, column 3: the property name "name"', 'Line 3, column 9: text must be in double',
                   'Line 5, column 3: a comma is missing', 'Line 5, column 25: NaN is not permitted', 'Line 5, column 31: remove the comma before "]"',
                   'Line 6, column 12: True must be written true', 'Line 7, column 11: the text "open," has no closing', 'Line 8, column 7: a colon is missing',
                   'Line 8, column 10: JSON has no comments', 'Line 9, column 14: \\d is not a JSON escape', 'Line 9, column 20: remove the comma before "}"')

    def test_syntax_and_schema_errors_together(self):
        text = '{"id": "x", "qty": 0, "items": [{"sku": 5},], "extra": 1, "name": None}'
        self.check(self.fault('json', 'parse', text, validateOutput=True, schemaText=ORDER_JSON), 'JSONParserException',
                   'remove the comma before "]"', 'None must be written null',  # and nothing about the type of name: its value is unknown
                   'Schema: $: Additional property is not permitted: extra', "Schema: id: 'x' is not of type 'integer'", 'Schema: qty: 0 is less than the minimum',
                   "Schema: items.0.sku: 5 is not of type 'string'")

    def test_open_structure_leaves_the_schema_for_later(self):
        fault = self.fault('json', 'parse', '{"id": [1, 2', validateOutput=True, schemaText=ORDER_JSON)
        self.check(fault, 'JSONParserException', '"[" is never closed', '"{" is never closed')
        self.assertIn('checked against its schema when', str(fault))

    def test_more_than_twenty_schema_errors(self):
        schema = json.dumps({'type': 'array', 'items': {'type': 'object', 'properties': {'a': {'type': 'integer'}}}})
        fault = self.fault('json', 'parse', json.dumps([{'a': 'x'}] * 150), validateOutput=True, schemaText=schema)
        self.assertEqual(fault.details['errorCount'], 150)
        self.assertIn(f'… and {150 - SHOWN} more', str(fault))

    def test_duplicate_keys_and_numbers(self):
        self.check(self.fault('json', 'parse', '{"a": 1, "a": 2, "b": {"c": 1, "c": 2}, "d": 1e999}', duplicateKeyPolicy='Error'), 'JSONParserException',
                   'Duplicate JSON key: a', 'Duplicate JSON key: c', 'is too large')

    def test_wrong_brackets(self):
        self.check(self.fault('json', 'parse', '{"a": [1, 2}, "b": tru}'), 'JSONParserException', '"]" is expected', '"tru"')
        self.check(self.fault('json', 'parse', '[{"a": 1], {"b": 2 "c": 3}]'), 'JSONParserException', '"}" is expected', 'a comma is missing')
        self.check(self.fault('json', 'parse', '{"a": 1}}'), 'JSONParserException', 'follows after the end')

    def test_one_error_is_one_line(self):
        fault = self.fault('json', 'parse', b'{"a": 1 "b": 2}')
        self.assertEqual(str(fault), 'The input is not valid JSON: Line 1, column 9: a comma is missing before this property')
        self.assertEqual(str(self.fault('json', 'parse', ' ')), 'The JSON input is empty')

    def test_line_breaks_in_text(self):
        self.check(self.fault('json', 'parse', '{"a": "one\ntwo",\n "b": "x\ty"}'), 'JSONParserException', 'write it as \\n', 'write it as \\t')

    def test_xsd_mode(self):
        self.check(self.fault('json', 'parse', '{"id":"x","item":[{"sku":"a","qty":"q"}],"total":"z",}', schemaType='XSD', schemaText=ORDER_XSD),
                   'JSONParserException', 'remove the comma', "order/id: 'x'", "attribute 'unit' is required", 'order/item: This element is not expected',
                   "order/item/qty: 'q'", "order/total: 'z'")


class RenderJson(Report):
    def test_values_without_a_json_form(self):
        self.check(self.fault('json', 'render', {'a': float('nan'), 'b': [1, float('inf')], 'c': {1, 2}}), 'JSONRenderException', 'a: nan', 'b.1: inf', 'c: a set')

    def test_schema_and_values(self):
        self.check(self.fault('json', 'render', {'id': 'x', 'qty': float('nan')}, validateInput=True, schemaText=ORDER_JSON), 'ValidationException',
                   "'name' is a required", "id: 'x'", 'qty: nan')

    def test_xml_source(self):
        self.check(self.fault('json', 'render', '<order>\n<id>x & y</id>\n<total>z</total></order>', schemaType='XSD', schemaText=ORDER_XSD),
                   'JSONRenderException', 'Line 2, column 7: "&"', "Schema: Line 2, order/id: 'x & y'", "Schema: Line 3, order/total: 'z'",
                   'Expected is one of ( note, date )', 'Expected is ( item )')


class ParseXml(Report):
    def test_every_syntax_error(self):
        text = ('<order>\n<id>1 & 2</id>\n<b>x</c>\n<d q=1 q="2">&nbsp;</d>\n<1b>y</1b>\n<p:z>a < b</p:z>\n<open>\n<last>1</last>\n</order>\ntext')
        self.check(self.fault('xml', 'parse', text), 'XMLParseException',
                   'Line 2, column 7: "&"', 'Line 3, column 5: "</c>" does not match <b>', 'Line 4, column 6: the value of the attribute "q" must be in quotation marks',
                   'Line 4, column 8: the attribute "q" of <d> is there twice', 'Line 4, column 14: the entity &nbsp;', "Invalid XML element name '1b'",
                   'the namespace prefix "p"', 'Line 6, column 8: "<"', 'Line 7, column 1: <open> is never closed', 'Line 10, column 1: the text "text" is after the end')

    def test_syntax_and_schema_errors_together(self):
        text = '<order>\n<id>1 & 2</id>\n<item unit="x"><sku>a</sku><qty>q</qty></itm>\n<total>z</total></order>'
        self.check(self.fault('xml', 'parse', text, validateOutput=True, schemaText=ORDER_XSD), 'ValidationException',
                   '"&" in text', '"</itm>" does not match <item>', "Schema: Line 2, order/id: '1 & 2'", 'Schema: Line 3, order/item: This element is not expected',
                   "Schema: Line 3, order/item/qty: 'q'", "Schema: Line 4, order/total: 'z'")

    def test_elements_after_a_wrong_element_are_checked(self):
        text = ('<order>\n<id>x</id>\n<item>\n<sku>a</sku><qty>q</qty></item>\n<bogus/>\n<item unit="1"><qty>1</qty></item>\n<total>z</total></order>')
        self.check(self.fault('xml', 'parse', text, validateOutput=True, schemaText=ORDER_XSD), 'ValidationException',
                   "Line 2, order/id: 'x'", "Line 3, order/item[1]: The attribute 'unit'", 'Line 3, order/item[1]: This element is not expected. Expected is one of ( note, date )',
                   "Line 4, order/item[1]/qty: 'q'", 'Line 5, order/bogus: This element is not expected', 'Line 6, order/item[2]/qty: This element is not expected. Expected is ( sku )',
                   "Line 7, order/total: 'z'")

    def test_every_missing_element(self):
        self.check(self.fault('xml', 'parse', '<order/>', validateOutput=True, schemaText=ORDER_XSD), 'ValidationException',
                   'Expected is ( id )', 'Expected is one of ( note, date )', 'Expected is ( item )', 'Expected is one of ( item, total )')

    def test_namespaced_schema(self):
        schema = ORDER_XSD.replace('<xs:schema ', '<xs:schema targetNamespace="urn:o" elementFormDefault="qualified" ', 1)
        for start, end in (('<o:order xmlns:o="urn:o"><o:id>x</o:id><o:bad/><o:total>z</o:total>', '</o:order>'),
                           ('<order xmlns="urn:o"><id>x</id><bad/><total>z</total>', '</order>')):
            fault = self.fault('xml', 'parse', start + end, validateOutput=True, schemaText=schema)
            self.assertEqual([error.split(': ')[0] for error in fault.details['errors']],
                             ['Line 1, order/id', 'Line 1, order/bad', 'Line 1, order/total', 'Line 1, order/total', 'Line 1, order/total'][:len(fault.details['errors'])])
            self.assertGreaterEqual(len(fault.details['errors']), 4)

    def test_documents_the_activity_accepts_stay_accepted(self):
        for text in ('<a>\x01</a>', '<a>&#x1;</a>', '<a b="1"/>', b'<a>\x93x\x94</a>', '\ufeff<?xml version="1.0"?><!-- c --><a><![CDATA[<&]]></a>'):
            self.assertIn('value', execute_format('xml', 'parse', {}, text))

    def test_root_name(self):
        self.check(self.fault('xml', 'parse', '<other>&</other>', rootElement='order'), 'XMLParseException', '"&"', 'Expected XML root order; found other')


class RenderXml(Report):
    def test_names_lists_and_characters(self):
        self.check(self.fault('xml', 'render', {'a b': 1, 'c': [1, [2, 3]], 'd': {'@x y': 1, 'e': 'a\x01b'}, 'f': '\x02'}), 'XMLRenderException',
                   "root/a b: Invalid XML element name 'a b'", 'root/c[2]: element', "root/d/@x y: Invalid XML attribute name", 'root/d/e: ', 'root/f: ')

    def test_value_and_schema_errors_together(self):
        value = {'order': {'id': 'x\x01', 'item': [{'@unit': 1, 'sku': 'a', 'qty': 'q'}], 'total': 'z'}}
        self.check(self.fault('xml', 'render', value, validateInput=True, schemaText=ORDER_XSD), 'XMLRenderException',
                   'order/id: XML element', "Schema: order/id: 'x?'", 'Schema: order/item: This element is not expected', "Schema: order/item/qty: 'q'", "Schema: order/total: 'z'")

    def test_xml_text_input(self):
        self.check(self.fault('xml', 'render', None, xmlString='<a>\x01<b>1 & 2</b></a>'), 'XMLRenderException', 'U+0001', '"&" in text')


CSV = 'id,qty,ok\n1,x,maybe\n"2,5,yes\n3,4,yes,extra\n4,z,no\n5,6,yes\n'
TYPES = {'fields': 'id,qty,ok', 'fieldTypes': 'integer,integer,boolean', 'strictColumns': True}


class ParseData(Report):
    def test_every_field_of_every_record(self):
        self.check(self.fault('flat', 'parse', CSV, **TYPES), 'ParseDataException', "Record 1 (line 2): field 'qty': invalid integer 'x'",
                   "Record 1 (line 2): field 'ok': invalid boolean 'maybe'", 'Line 3: Unterminated quoted field', 'Record 3 (line 4): Column count 4',
                   "Record 4 (line 5): field 'qty': invalid integer 'z'")

    def test_error_rows_name_every_field(self):
        result = execute_format('flat', 'parse', {**TYPES, 'continueOnError': True}, CSV)
        self.assertEqual(result['records'], [{'id': 5, 'qty': 6, 'ok': True}])
        self.assertEqual(result['ErrorRows']['error'][0]['message'],
                         "field 'qty': invalid integer 'x'; field 'ok': invalid boolean 'maybe' (use true/false, yes/no, y/n or 1/0)")
        self.assertEqual(set(result['ErrorRows']['error'][0]), {'recordNumber', 'message', 'raw', 'lineNumber'})

    def test_header_and_records(self):
        self.check(self.fault('flat', 'parse', 'id,,id\nx,2,3\n', fields='id,qty', fieldTypes='integer,integer', strictColumns=True), 'ParseDataException',
                   '(column 2)', "'id' is there 2 times", 'missing: qty', "Record 1 (line 2): field 'id'")

    def test_fixed_width(self):
        self.check(self.fault('flat', 'parse', 'ab1x\nabc12345\nabc 12\n', format='fixed', fields='a,b', widths='3,3', fieldTypes='string,integer', strictColumns=True),
                   'ParseDataException', 'Record 1 (line 1): Fixed-width line length 4', "Record 1 (line 1): field 'b'", 'Record 2 (line 2): Fixed-width line length 8')

    def test_schema_errors_keep_the_record_number(self):
        self.check(self.fault('flat', 'parse', 'a,d\n1,2020-01-01\n"bad,1\n2,x\n3,y\n', validateOutput=True, schemaText=ROWS_XSD), 'ParseDataException',
                   'Line 3: Unterminated', "Record 3, field 'd': 'x'", "Record 4, field 'd': 'y'")

    def test_one_error_is_one_line(self):
        self.assertEqual(str(self.fault('flat', 'parse', 'a\n1\nx\n', fields='a', fieldTypes='integer')), "Record 2 (line 3): field 'a': invalid integer 'x'")

    def test_json_field(self):
        self.check(self.fault('flat', 'parse', 'a|b\n{"x":1,}|{y:1,"z":tru}\n', delimiter='|', fields='a,b', fieldTypes='json,json', separatorRule='any-character'),
                   'ParseDataException', "field 'a'", "field 'b': Line 1, column 2", "field 'b': Line 1, column 10")

    def test_the_report_is_bounded(self):
        fault = self.fault('flat', 'parse', 'a\n' + 'x\n' * 5000, fields='a', fieldTypes='integer')
        self.assertEqual(fault.details['errorCount'], LIMIT)
        self.assertIn(f'at least {LIMIT} errors', str(fault))

    def test_stream(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, 'in.csv'), Path(folder, 'out.jsonl')
            source.write_text('id,qty\n' + ''.join(f'{n},{"x" if n % 400 == 0 else n}\n' for n in range(1, 1300)))
            config = {'streaming': True, 'fileName': str(source), 'streamOutputFile': str(target), 'fields': 'id,qty', 'fieldTypes': 'integer,integer'}
            self.check(self.fault('flat', 'parse', None, **config), 'ParseDataException', 'Record 400', 'Record 800', 'Record 1200')
            self.assertEqual([item.name for item in Path(folder).iterdir()], ['in.csv'])
            result = execute_format('flat', 'parse', {**config, 'continueOnError': True}, None)
            self.assertEqual((result['recordCount'], result['errorCount']), (1296, 3))

    def test_stream_rules(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, 'in.csv')
            source.write_text('id,qty\n1,1\n1,2\n2,x\n1,3\n')
            config = {'streaming': True, 'fileName': str(source), 'streamOutputFile': str(Path(folder, 'out')), 'fields': 'id,qty', 'fieldTypes': 'integer,integer',
                      'wholeFileValidation': True}
            self.check(self.fault('flat', 'parse', None, **config, wholeFileRules={'uniqueKeys': [['/id']]}), 'ParseDataException',
                       'Record 2: Whole-file duplicate key', 'Record 4: Whole-file duplicate key', "Record 3 (line 4): field 'qty'")
            source.write_text('id,qty\n1,1\n')
            self.check(self.fault('flat', 'parse', None, **config, wholeFileRules={'minRecords': 5, 'totals': [{'name': 'sum', 'path': '/qty', 'expected': '9'}]}),
                       'ParseDataException', 'minimum records not met: 1 of 5', 'total mismatch: sum is 1, 9 is expected')

    def test_grouped_file(self):
        layouts = {'header': {'match': {'column': 0, 'value': 'H'}, 'fields': 'kind,id'},
                   'detail': {'match': {'column': 0, 'value': 'D'}, 'fields': 'kind,qty', 'fieldTypes': 'string,integer'},
                   'trailer': {'match': {'column': 0, 'value': 'T'}, 'fields': 'kind,count', 'fieldTypes': 'string,integer'},
                   'trailerChecks': [{'kind': 'count', 'trailerPath': '/count'}]}
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, 'in.txt')
            source.write_text('D,1\nH,1\nD,x\nD,y\nT,9\nX,1\nH,2\nD,1\nT,5\nH,3\nD,1\n')
            fault = self.fault('flat', 'parse', None, streaming=True, groupRecords=True, recordLayouts=layouts, fileName=str(source), streamOutputFile=str(Path(folder, 'out')))
            self.check(fault, 'ParseDataException', 'Line 1: detail record without', "Line 3: field 'qty': invalid integer 'x'", "Line 4: field 'qty': invalid integer 'y'",
                       'Line 6: Grouped record matches zero', 'Line 9: Trailer count control mismatch', 'End of file before group trailer')
            self.assertFalse(Path(folder, 'out').exists())


class RenderData(Report):
    def test_every_record_and_field(self):
        records = [{'a': float('inf'), 'b': float('nan')}, 'text', {'a': 2}, {'a': 1, 'b': 2, 'c': 3}, None]
        self.check(self.fault('flat', 'render', records, fields='a,b', strictColumns=True), 'RenderDataException', "Record 1: field 'a'", "Record 1: field 'b'",
                   'Record 2: Render Data requires record objects; this is text', 'Record 3: Rendered record fields do not match configured field names; missing: b',
                   'Record 4: Rendered record fields do not match configured field names; not expected: c', 'Record 5: Render Data requires')

    def test_fixed_width(self):
        records = [{'a': 12345, 'b': 'x\ny'}, {'a': 1, 'b': 'z'}, {'a': 99999, 'b': 'z'}]
        self.check(self.fault('flat', 'render', records, format='fixed', fields='a,b', widths='3,3'), 'RenderDataException',
                   'Record 1: Value exceeds fixed field width: a has 5 characters, 3 fit', "Record 1: field 'b'", 'Record 3: Value exceeds')

    def test_schema(self):
        records = [{'a': '1', 'd': 'x'}, {'a': '1', 'd': '2020-01-01'}, {'a': '2', 'd': 'y'}]
        self.check(self.fault('flat', 'render', records, validateInput=True, schemaText=ROWS_XSD), 'ValidationException', "Record 1, field 'd': 'x'", "Record 3, field 'd': 'y'")

    def test_nested_fields(self):
        config = {'fields': 'id,city', 'nestedRecords': True, 'fieldPaths': {'city': '/address/city'}, 'strictColumns': True}
        self.check(self.fault('flat', 'render', [{'zip': 1}, {'id': 1, 'address': {'city': 'x', 'no': 2}}], **config), 'RenderDataException',
                   'Record 1: Missing nested field: id', 'Record 1: Missing nested field: city', 'Record 1: Undeclared nested field: zip',
                   'Record 2: Undeclared nested field: address.no')

    def test_stream(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, 'in.jsonl')
            source.write_text('{"id":1,"qty":1}\n{"id":2,}\n[1]\n' + ''.join(json.dumps({'id': n, **({} if n % 400 == 0 else {'qty': n})}) + '\n' for n in range(4, 1300)))
            fault = self.fault('flat', 'render', None, streaming=True, streamInputFile=str(source), streamOutputFile=str(Path(folder, 'out')), fields='id,qty', strictColumns=True)
            self.check(fault, 'RenderDataException', 'Line 2, column 8: remove the comma', 'Line 3: Render Data stream requires', 'Record 400: ', 'Record 800: ', 'Record 1200: ')


class Scanners(unittest.TestCase):
    """The scanners run after a refusal only, and must then name what is wrong, never something that is right."""

    def value(self, pick, depth=0):
        kind = pick.randrange(8 if depth < 4 else 5)
        if kind < 5:
            return pick.choice([None, True, 0, -12.5, 1e30, '', 'a "b" \\ \n\té😀', "it's", '// no', 'x,}', 10 ** 20])
        if kind < 7:
            return {pick.choice(['a', 'b c', 'é', '', '1']) + str(n): self.value(pick, depth + 1) for n in range(pick.randrange(4))}
        return [self.value(pick, depth + 1) for _ in range(pick.randrange(4))]

    def test_valid_json_has_no_errors(self):
        pick = random.Random(7)
        for _ in range(3000):
            value = self.value(pick)
            text = json.dumps(value, ensure_ascii=pick.random() < .5, indent=pick.choice([None, 1]))
            reader = JsonReader(text)
            self.assertEqual((reader.errors, reader.value, reader.certain), ([], value, True), text)

    def test_damaged_json_always_has_an_error(self):
        pick = random.Random(8)
        for _ in range(8000):
            text = json.dumps(self.value(pick), ensure_ascii=False, indent=pick.choice([None, 1]))
            for _ in range(pick.randrange(1, 4)):
                at = pick.randrange(len(text) + 1)
                text = text[:at] + pick.choice(['', ',', '"', '}', ']', '{', ':', '\\', 'x', "'", '\n', '1']) + text[at + pick.randrange(3):]
            try:
                valid = 'inf' not in repr(json.loads(text, parse_constant=int))
            except ValueError:
                valid = False
            self.assertEqual(bool(JsonReader(text).errors), not valid, repr(text))

    def element(self, pick, depth=0):
        name = pick.choice(['a', 'b', 'é', 'n:c', 'd-1'])
        attributes = ''.join(f' {key}={quote}{pick.choice(["", "1", "a &amp; b", "x>y", "&#233;"])}{quote}' for key in pick.sample(['p', 'q', 'n:r'], pick.randrange(3))
                             for quote in pick.choice('"\''))
        if pick.random() < .2:
            return f'<{name}{attributes} />'
        inner = ''.join(pick.choice(['text', ' ', '&lt;', '<![CDATA[<&]]>', '<!-- c -->', '<?pi x?>', '>', "'"]) if depth > 3 or pick.random() < .5
                        else self.element(pick, depth + 1) for _ in range(pick.randrange(4)))
        return f'<{name}{attributes}>{inner}</{name} >'

    def document(self, pick):
        return pick.choice(['', '<?xml version="1.0"?>\n']) + '<root xmlns:n="urn:n">' + self.element(pick) + '</root>\n'

    def test_valid_xml_has_no_errors(self):
        pick = random.Random(9)
        for _ in range(3000):
            text = self.document(pick)
            etree.fromstring(text.encode())
            reader = XmlReader(text, strict=True)
            self.assertEqual((reader.errors, reader.repaired), ([], text))

    def test_damaged_xml_always_has_an_error(self):
        pick = random.Random(10)
        repaired = 0
        for _ in range(8000):
            text = self.document(pick)
            for _ in range(pick.randrange(1, 4)):
                at = pick.randrange(len(text) + 1)
                text = text[:at] + pick.choice(['', '<', '>', '&', '"', '/', '=', ' ', 'x', '</a>', '<b>', ';', '\n']) + text[at + pick.randrange(3):]
            try:
                etree.fromstring(text.encode())
                valid = True
            except etree.XMLSyntaxError as error:
                if 'not a valid URI' in str(error):
                    continue  # refused by lxml only; the activity reads it
                valid = False
            reader = XmlReader(text, strict=True)
            if valid:
                self.assertEqual(reader.errors, [], repr(text))
            elif reader.errors and reader.repaired is not None:
                repaired += 1
                try:
                    etree.fromstring(reader.repaired.encode())  # the repaired text can be checked against a schema
                except etree.XMLSyntaxError as error:
                    self.assertIn('not a valid URI', str(error), repr(text))
            self.assertEqual(bool(reader.errors), not valid, repr(text))
        self.assertGreater(repaired, 500)

    def test_large_damaged_inputs_are_read_quickly(self):
        rows = ',\n'.join('{"id": %d, "name": "Anna", "ok": tru}' % n for n in range(60_000))
        elements = '\n'.join(f'<r><id>{n}</id><n>a & b</n></r>' for n in range(60_000))
        for kind, text in (('json', f'[{rows}]'), ('xml', f'<d>{elements}</d>'), ('json', '[' * 200_000), ('xml', '<a>' * 200_000), ('json', '"' * 200_001), ('xml', '<a b="' * 50_000)):
            started = time.perf_counter()
            with self.assertRaises(MinaFault):
                execute_format(kind, 'parse', {}, text)
            self.assertLess(time.perf_counter() - started, 15, (kind, text[:20]))


def project(kind, operation, config):
    activities = [{'id': 'start', 'type': 'start', 'name': 'Start'},
                  {'id': 'step', 'type': kind, 'name': 'Step', 'config': {'operation': operation, **config}},
                  {'id': 'end', 'type': 'end', 'name': 'End'},
                  {'id': 'catch', 'type': 'catch', 'name': 'Catch', 'config': {'catchAll': True}}]
    return Project.model_validate({'id': 'report', 'name': 'Report', 'active_task_id': 'main', 'resources': [], 'properties': {'local': []}, 'tasks': [{
        'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': activities,
        'transitions': [{'id': 't1', 'source': 'start', 'target': 'step'}, {'id': 't2', 'source': 'step', 'target': 'end'}, {'id': 't3', 'source': 'catch', 'target': 'end'}]}]})


CASES = {
    'parse json': ('json', 'parse', {}, '{"a": 1,, "b": tru}', 2),
    'render json': ('json', 'render', {'validateInput': True, 'schemaText': ORDER_JSON}, {'id': 'x', 'qty': 0}, 3),
    'parse xml': ('xml', 'parse', {}, '<a><b>1 & 2</c></a>', 2),
    'render xml': ('xml', 'render', {}, {'a b': 1, 'c d': 2}, 2),
    'parse data': ('flat', 'parse', TYPES, CSV, 5),
    'render data': ('flat', 'render', {'fields': 'a,b', 'strictColumns': True}, [{'a': 1}, {'b': 2}], 2),
}


class EveryRuntime(unittest.IsolatedAsyncioTestCase):
    """A Catch step receives the complete list in Run, Debug and the exported application."""

    def errors(self, output):
        fault = output if 'details' in output else next(value for value in output.values() if isinstance(value, dict) and 'details' in value)
        return fault['details']['errors']

    async def test_run_and_debug(self):
        for name, (kind, operation, config, payload, count) in CASES.items():
            with self.subTest(name):
                item = project(kind, operation, config)
                result = await WorkflowRuntime().run(item.tasks[0], payload, {}, {}, project=item)
                self.assertEqual(result.status, 'completed', result.logs[-2:])
                self.assertEqual(len(self.errors(result.output)), count)
                manager = DebugManager(WorkflowRuntime())
                view = manager.start(item, 'main', payload, {}, {}, [], 'local')
                while view['status'] not in ('completed', 'failed', 'stopped'):
                    view = await manager.action(view['sessionId'], 'continue')
                self.assertEqual(view['status'], 'completed')
                self.assertEqual(self.errors(view['output']), self.errors(result.output))

    async def test_a_failed_job_logs_the_list(self):
        item = project('json', 'parse', {})
        item.tasks[0].activities = [step for step in item.tasks[0].activities if step.type != 'catch']
        item.tasks[0].transitions = item.tasks[0].transitions[:2]
        result = await WorkflowRuntime().run(item.tasks[0], '{"a": 1,, "b": tru}', {}, {}, project=item)
        self.assertEqual(result.status, 'failed')
        self.assertTrue(any('2 errors\n1. Line 1, column 9' in entry['message'] and entry['level'] == 'ERROR' for entry in result.logs))

    def test_exported_application(self):
        def run(case):
            name, (kind, operation, config, payload, count) = case
            item = project(kind, operation, config)
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                for path, content in engine_python_files(item.model_dump(mode='json'), {'local': []}).items():
                    target = Path(folder) / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
                environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
                done = subprocess.run([sys.executable, 'run.py', '--task', 'main', '--input', json.dumps(payload)], cwd=folder, env={**environment, 'PYTHONUTF8': '1'},
                                      capture_output=True, text=True, encoding='utf-8', timeout=120)
            return name, count, done
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(3) as pool:
            for name, count, done in pool.map(run, CASES.items()):
                with self.subTest(name):
                    self.assertIn(f'"errorCount": {count}', done.stdout.replace('"errorCount":' + str(count), f'"errorCount": {count}'), done.stderr[-800:])


if __name__ == '__main__':
    unittest.main()
