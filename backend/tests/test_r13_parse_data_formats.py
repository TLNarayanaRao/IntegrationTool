"""R13 parse audit: Parse/Render Data (CSV, fixed width), XML render and exact JSON.

Each test pins a bug found in the parse-activity audit; perf tests use
generous bounds so they only catch order-of-magnitude regressions.
"""
import base64
import random
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

from app.data_formats import execute_format, simple_records_xml
from app.faults import MinaFault
from app.json_exact import dumps_exact


def parse(text, **cfg):
    return execute_format('flat', 'parse', {'noOfRecords': -1, **cfg}, text)


def render(records, **cfg):
    return execute_format('flat', 'render', {'records': records, **cfg}, None)


class ParseDataTyping(unittest.TestCase):
    def assert_fault(self, call, fault, *fragments):
        with self.assertRaises(MinaFault) as caught:
            call()
        self.assertEqual(caught.exception.fault_type, fault)
        for fragment in fragments:
            self.assertIn(fragment, str(caught.exception))
        return str(caught.exception)

    def test_numeric_fields_reject_python_only_syntax(self):
        # int('1_000') == 1000 and int('١٢') == 12 in Python; neither is CSV data.
        for text in ('1_000', '\u0661\u0662', '0x10', '1.0'):
            with self.subTest(text=text):
                self.assert_fault(lambda: parse(f'a\n{text}\n', fieldTypes='integer'), 'ParseDataException', 'invalid integer')
        for text in ('1_0.5', '1,5', '--1'):
            with self.subTest(text=text):
                self.assert_fault(lambda: parse(f'a\n"{text}"\n', fieldTypes='decimal'), 'ParseDataException', 'invalid decimal')
        self.assert_fault(lambda: parse('a\nNaN\n', fieldTypes='double'), 'ParseDataException', 'Non-finite')
        self.assertEqual(parse('a,b,c\n -42 ,+.5,1e3\n', fieldTypes='integer,decimal,double')['records'],
                         [{'a': -42, 'b': 0.5, 'c': 1000.0}])
        self.assertEqual(parse('a\n12345678901234567.89\n', fieldTypes='decimal')['records'][0]['a'],
                         Decimal('12345678901234567.89'))
        self.assertEqual(parse('a\n007\n')['records'], [{'a': '007'}])  # untyped keeps leading zeros

    def test_errors_name_record_line_and_field(self):
        message = self.assert_fault(lambda: parse('id,flag\n1,yes\n\n2,maybe\n', fieldTypes='integer,boolean'),
                                    'ParseDataException', 'Record 2 (line 4)', "field 'flag'", "'maybe'")
        self.assertNotIn('Traceback', message)
        self.assert_fault(lambda: parse('a,b\n1,2\n"x,2\n3,4\n'), 'ParseDataException', 'Line 3', 'Unterminated quoted field')
        self.assert_fault(lambda: parse('a,b\n"x"y,2\n'), 'ParseDataException', 'Line 2', 'after a closing quote')
        self.assert_fault(lambda: parse('a\nx\n', format='fixed', fields='a,b', widths='3,x'),
                          'ParseDataException', "Fixed widths must be comma-separated integers; got 'x'")
        self.assert_fault(lambda: parse('a\n', format='fixed', fields='a', fieldOffsets='0-3'),
                          'ParseDataException', 'start:end')
        self.assert_fault(lambda: parse(None), 'ParseDataException', 'received nothing')

    def test_continue_on_error_reports_line_numbers(self):
        result = parse('a,b\n"x,2\n3,4\n5,z\n', fieldTypes='integer,integer', continueOnError=True)
        self.assertEqual(result['records'], [{'a': 3, 'b': 4}])
        errors = result['ErrorRows']['error']
        self.assertEqual([(e['recordNumber'], e['lineNumber']) for e in errors], [(1, 2), (3, 4)])
        self.assertIn("field 'b': invalid integer 'z'", errors[1]['message'])

    def test_binary_input_decodes_like_a_file(self):
        self.assertEqual(parse(b'\xef\xbb\xbfa,b\r\n1,\xc3\xa9\r\n')['records'], [{'a': '1', 'b': '\u00e9'}])
        self.assertEqual(parse('a\n\u00e9\n'.encode('latin-1'), fileEncoding='latin-1')['records'], [{'a': '\u00e9'}])
        # Windows-1252 bytes without a configured encoding are read, an explicit encoding is strict.
        self.assertEqual(parse(b'a\n\xff\n')['records'], [{'a': '\u00ff'}])
        self.assert_fault(lambda: parse(b'a\n\xff\n', fileEncoding='utf-8'), 'ParseDataException', 'position')

    def test_batched_file_cursor_still_resumes_without_whole_file_seek_cookies(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rows.csv'
            path.write_text('n\n' + ''.join(f'{i}\n' for i in range(7)), encoding='utf-8')
            cursors, seen = {}, []
            for _ in range(5):
                result = execute_format('flat', 'parse', {'inputSource': 'File path', 'fileName': str(path), 'noOfRecords': 3,
                                                          'fieldTypes': 'integer'}, None, cursors, 'Parse')
                seen.extend(record['n'] for record in result['records'])
                if result['done']: break
            self.assertEqual(seen, list(range(7)))
            whole = execute_format('flat', 'parse', {'inputSource': 'File path', 'fileName': str(path), 'noOfRecords': -1}, None)
            self.assertEqual(whole['recordCount'], 7)


class RenderData(unittest.TestCase):
    def test_values_render_with_json_spelling(self):
        content = render([{'flag': True, 'off': False, 'obj': {'x': [1, None]}, 'none': None, 'n': Decimal('1.10')}])['content']
        self.assertEqual(content, 'flag,off,obj,none,n\ntrue,false,"{""x"":[1,null]}",,1.10\n')
        fixed = execute_format('flat', 'render', {'format': 'fixed', 'fields': 'a,b', 'widths': '5,3', 'records': [{'a': True, 'b': None}]}, None)
        self.assertEqual(fixed['content'], 'true    ')

    def test_ragged_records_keep_every_column(self):
        # Columns used to come from the first record only; later keys were dropped.
        self.assertEqual(render([{'a': 1}, {'a': 2, 'b': 3}])['content'], 'a,b\n1,\n2,3\n')
        self.assertEqual(render([])['content'], '')
        self.assertEqual(render([], fields='a,b')['content'], 'a,b\n')

    def test_render_errors_name_the_record(self):
        with self.assertRaises(MinaFault) as caught:
            render([{'a': 1.5}, {'a': float('nan')}])
        self.assertEqual(caught.exception.fault_type, 'RenderDataException')
        self.assertIn('Record 2', str(caught.exception))
        with self.assertRaises(MinaFault) as caught:
            execute_format('flat', 'render', {'format': 'fixed', 'fields': 'a', 'widths': '2', 'records': [{'a': 'ok'}, {'a': 'x\ny'}]}, None)
        self.assertIn('Record 2', str(caught.exception))

    def test_round_trip_parse_render_parse(self):
        records = [{'id': '1', 'text': 'he said "hi", then\r\nleft', 'flag': 'true', 'amt': '12345678901234567.89'},
                   {'id': '2', 'text': 'semi;colon||pipe', 'flag': 'false', 'amt': '-0.5'}]
        types = 'integer,string,boolean,decimal'
        for delimiter in (',', ';', '\t', '||'):
            with self.subTest(delimiter=delimiter):
                first = parse(render(records, delimiter=delimiter)['content'], delimiter=delimiter, fieldTypes=types)['records']
                again = parse(render(first, delimiter=delimiter)['content'], delimiter=delimiter, fieldTypes=types)['records']
                self.assertEqual(first, again)
                self.assertEqual(first[0]['text'], records[0]['text'])
                self.assertIs(first[1]['flag'], False)
                self.assertEqual(first[0]['amt'], Decimal('12345678901234567.89'))


class ParsedXmlString(unittest.TestCase):
    def test_fast_serializer_matches_elementtree(self):
        rng = random.Random(13)
        alphabet = ['a', '&', '<', '>', '"', "'", ' ', '\u00e9', '\n', '']
        for _ in range(200):
            records = [{f'f{j}': rng.choice([None, True, False, 0, 1.5, Decimal('2.50'),
                                             ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 6)))])
                        for j in range(rng.randint(0, 4))} for _ in range(rng.randint(0, 4))]
            root = ElementTree.Element('rows')
            for record in records:
                item = ElementTree.SubElement(root, 'row')
                for key, value in record.items():
                    child = ElementTree.SubElement(item, key)
                    if value is not None: child.text = str(value).lower() if isinstance(value, bool) else str(value)
            self.assertEqual(simple_records_xml('rows', 'row', records, str), ElementTree.tostring(root, encoding='unicode'))

    def test_json_fields_appear_as_json_in_parsed_xml(self):
        result = parse('payload\n"{""a"":[1,true]}"\n', fieldTypes='json')
        self.assertEqual(result['records'], [{'payload': {'a': [1, True]}}])
        self.assertIn('<payload>{"a":[1,true]}</payload>', result['xml'])


class RenderXmlMessages(unittest.TestCase):
    def assert_render_fault(self, value, *fragments):
        with self.assertRaises(MinaFault) as caught:
            execute_format('xml', 'render', {'rootElement': 'r', 'value': value}, None)
        self.assertEqual(caught.exception.fault_type, 'XMLRenderException')
        for fragment in fragments:
            self.assertIn(fragment, str(caught.exception))

    def test_invalid_names_and_characters_are_named(self):
        self.assert_render_fault({'a b': 1}, "Invalid XML element name 'a b'")
        self.assert_render_fault({1: 'x'}, "Invalid XML element name '1'")  # was a raw AttributeError
        self.assert_render_fault({'a': 'x\x01y'}, "element 'a'", 'U+0001')
        self.assert_render_fault({'@bad attr': 'x'}, "Invalid XML attribute name 'bad attr'")
        self.assert_render_fault({'p:x': 1}, 'Namespace prefix p')  # still verified by the formatter

    def test_valid_documents_render_unchanged(self):
        content = execute_format('xml', 'render', {'rootElement': 'r', 'value': {'@id': 'x', 'a': [1, 2], 'b': None, 'c': True,
                                                                                    'd': 'x & <y>', '\u00e9l\u00e9ment': 1}}, None)['content']
        self.assertEqual(content, '<?xml version="1.0" encoding="UTF-8"?>\n<r id="x"><a>1</a><a>2</a><b/><c>true</c>'
                                  '<d>x &amp; &lt;y&gt;</d><\u00e9l\u00e9ment>1</\u00e9l\u00e9ment></r>')

    def test_xml_security_limits_still_hold(self):
        for payload in ('<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>',
                        '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a SYSTEM "file:///etc/passwd"><a/>'.encode('utf-16')):
            with self.assertRaises(MinaFault) as caught:
                execute_format('xml', 'parse', {}, payload)
            self.assertEqual(caught.exception.fault_type, 'XMLParseException')
            self.assertIn('DTD', str(caught.exception))
        binary = {'bytes': base64.b64encode(b'\xef\xbb\xbf<a>1</a>').decode()}
        self.assertEqual(execute_format('xml', 'parse', {'inputStyle': 'Binary'}, binary)['value'], '1')


class JsonExact(unittest.TestCase):
    def test_json_indent_message(self):
        with self.assertRaises(MinaFault) as caught:
            execute_format('json', 'render', {'value': {'a': 1}, 'prettyPrint': True, 'indent': 'x'}, None)
        self.assertIn('integer between 0 and 16', str(caught.exception))

    def test_many_decimals_serialize_in_linear_time(self):
        values = [Decimal(f'{i}.10') for i in range(40000)]
        started = time.perf_counter()
        content = dumps_exact({'v': values, 's': '@@mina-decimal-not-a-token@@'}, separators=(',', ':'))
        elapsed = time.perf_counter() - started
        self.assertTrue(content.startswith('{"v":[0.10,1.10,2.10'), content[:40])
        self.assertTrue(content.endswith('39999.10],"s":"@@mina-decimal-not-a-token@@"}'))
        self.assertLess(elapsed, 5.0)  # was ~40 s (quadratic token replacement)


class ParsePerformance(unittest.TestCase):
    def test_large_csv_parse_and_render(self):
        rows = 100000
        text = 'id,name,amount,active,note\n' + ''.join(f'{i},"Name {i}",{i}.25,true,"a, ""b"""\n' for i in range(rows))
        started = time.perf_counter()
        result = parse(text, fieldTypes='integer,string,decimal,boolean,string')
        parsed = time.perf_counter() - started
        self.assertEqual(result['recordCount'], rows)
        self.assertTrue(result['xml'].endswith('<note>a, "b"</note></record></records>'))
        started = time.perf_counter()
        content = render(result['records'])['content']
        rendered = time.perf_counter() - started
        self.assertTrue(content.endswith(f'{rows - 1},Name {rows - 1},{rows - 1}.25,true,"a, ""b"""\n'))
        # 100k rows: ~2.4 s parse / ~0.4 s render here (was ~3.4 s / 0.3 s; 1M rows 43 s -> 17 s).
        self.assertLess(parsed, 30.0)
        self.assertLess(rendered, 15.0)


if __name__ == '__main__':
    unittest.main()
