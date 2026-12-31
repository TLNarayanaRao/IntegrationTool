"""Every kind of emoji and every Unicode character, in every position of JSON, XML, CSV,
fixed-width and mapped data. Texts are compared exactly: no character may be lost,
replaced, reordered or normalised."""
import asyncio
import json
import unittest

from lxml import etree

from app.data_formats import cut_text, execute_format
from app.models import Project
from app.runtime import WorkflowRuntime

ZWJ, VS16, VS15 = '\u200d', '\ufe0f', '\ufe0e'
TONES = [chr(point) for point in range(0x1F3FB, 0x1F400)]
SAMPLES = {
    'rose': '\U0001F339', 'wilted rose': '\U0001F940', 'tulip': '\U0001F337',
    'smile': '\U0001F600', 'crying': '\U0001F62D', 'holding tears': '\U0001F979', 'melting': '\U0001FAE0',
    'newest face': '\U0001FAE9', 'cat face': '\U0001F63B', 'clown': '\U0001F921', 'text smile': '\u263A', 'styled smile': '\u263A' + VS16,
    'heart': '\u2764', 'red heart': '\u2764' + VS16, 'broken heart': '\U0001F494', 'two hearts': '\U0001F495',
    'pink heart': '\U0001FA77', 'burning heart': '\u2764' + VS16 + ZWJ + '\U0001F525', 'heart suit': '\u2665' + VS15,
    'family': ZWJ.join(['\U0001F468', '\U0001F469', '\U0001F467', '\U0001F466']),
    'couple': '\U0001F469' + ZWJ + '\u2764' + VS16 + ZWJ + '\U0001F48B' + ZWJ + '\U0001F468',
    'mixed handshake': '\U0001FAF1' + TONES[0] + ZWJ + '\U0001FAF2' + TONES[4],
    'doctor': '\U0001F469' + TONES[2] + ZWJ + '\u2695' + VS16,
    'flag India': '\U0001F1EE\U0001F1F3', 'flags': '\U0001F1EE\U0001F1F3\U0001F1FA\U0001F1F8',
    'flag England': '\U0001F3F4' + ''.join(chr(0xE0000 + ord(letter)) for letter in 'gbeng') + '\U000E007F',
    'rainbow flag': '\U0001F3F3' + VS16 + ZWJ + '\U0001F308', 'keycap 1': '1' + VS16 + '\u20E3', 'keycap #': '#' + VS16 + '\u20E3',
    'telephone': '\u260E', 'copyright': '\u00A9', 'trade mark': '\u2122' + VS16, 'euro': '\u20AC', 'arrows': '\u2194' + VS16 + '\u27A1',
    **{f'thumb {index}': '\U0001F44D' + tone for index, tone in enumerate(TONES)},
    'accents': 'e\u0301 \u00E9 n\u0303', 'Hindi': '\u0928\u092E\u0938\u094D\u0924\u0947', 'Arabic': '\u200F\u0645\u0631\u062D\u0628\u0627\u200E',
    'rare Han': '\U00020BB7\u91CE\u5BB6', 'smart quotes': '\u201Cx\u201D \u2018y\u2019 \u2013 \u2026', 'spaces': 'a\u00A0b\u2003c\u200Bd\u3000e',
    'separators': 'a\u2028b\u2029c\u0085d', 'private use': '\uE000\U000F0000', 'BOM inside': 'a\uFEFFb',
}
# Start, end, middle, alone, repeated, beside characters that the formats treat specially.
PATTERNS = {
    'alone': '{}', 'start': '{}text', 'end': 'text{}', 'middle': 'te{}xt', 'doubled': '{0}{0}', 'spaced': 'a {0} b {0} c',
    'JSON signs': '{{"{0}":[{0}]}}\\{0}', 'XML signs': '<{0}>&{0};]]>{0}', 'CSV signs': '"{0}",{0};{0}|{0}', 'lines': '{0}\n{0}\n\n{0}',
}
# Every character of Unicode except controls, surrogates and noncharacters.
EVERY = [chr(point) for point in range(0x20, 0x110000)
         if not 0x7F <= point <= 0x9F and not 0xD800 <= point <= 0xDFFF and not 0xFDD0 <= point <= 0xFDEF and point & 0xFFFE != 0xFFFE]
AT = {'x': 0, 'y': 0}


def texts():
    for name, sample in SAMPLES.items():
        for pattern, shape in PATTERNS.items():
            yield f'{name}, {pattern}', shape.format(sample)


def json_text(value, **options): return execute_format('json', 'render', options, value)
def json_value(text, **options): return execute_format('json', 'parse', options, text)


def first_text(result):
    """The rendered text, whatever the operation calls it."""
    if isinstance(result, str): return result
    for key in ('jsonString', 'json', 'xmlString', 'xml', 'text', 'content'):
        if isinstance(result.get(key), str): return result[key]
    raise AssertionError(f'no text in {list(result)}')


def flow(mappings, value, properties):
    project = Project(id='p', name='p', resources=[], schemas=[], properties={}, tasks=[{
        'id': 't', 'name': 't', 'kind': 'subtask', 'activities': [
            {'id': 'Start', 'name': 'Start', 'type': 'start', 'position': AT, 'config': {}},
            {'id': 'M', 'name': 'M', 'type': 'mapper', 'position': AT, 'config': {
                'targetSchemaText': json.dumps({'type': 'object', 'properties': properties}), 'mappings': mappings}},
            {'id': 'End', 'name': 'End', 'type': 'end', 'position': AT, 'config': {}}],
        'transitions': [{'id': 'a', 'source': 'Start', 'target': 'M'}, {'id': 'b', 'source': 'M', 'target': 'End'}]}])
    result = asyncio.run(WorkflowRuntime().run(project.tasks[0], value, {}, {}, project=project))
    if result.status != 'completed': raise AssertionError([entry['message'] for entry in result.logs if entry['level'] == 'ERROR'])
    return result.output


class EmojiFormatTests(unittest.TestCase):
    maxDiff = 600

    def same(self, expected, actual, name):
        if expected != actual: self.fail(f'{name}: {ascii(expected)[:200]} became {ascii(actual)[:200]}')

    def test_json_values_and_keys(self):
        value = {'text': dict(texts()), 'list': [text for _, text in texts()], 'keys': {text: text for _, text in texts()}}
        for options in ({}, {'asciiOnly': True}, {'prettyPrint': False}):
            rendered = first_text(json_text(value, **options))
            self.same(value, json.loads(rendered), f'render {options}')
            self.same(value, json_value(rendered), f'parse {options}')
            for encoding in ('utf-8', 'utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be'):
                self.same(value, json_value(rendered.encode(encoding)), f'parse {encoding}')

    def test_xml_text_attributes_cdata_and_comments(self):
        for name, text in texts():
            root = etree.Element('order', note=text)
            etree.SubElement(root, 'text').text = text
            if ']]>' not in text: etree.SubElement(root, 'cdata').text = etree.CDATA(text)
            for encoding in ('utf-8', 'utf-16', 'us-ascii', 'iso-8859-1'):
                if encoding in ('us-ascii', 'iso-8859-1') and ']]>' not in text: etree.strip_elements(root, 'cdata')
                source = etree.tostring(root, encoding=encoding, xml_declaration=True)
                output = execute_format('xml', 'parse', {}, source)
                found = json.dumps(output, ensure_ascii=False, default=str)
                self.assertGreaterEqual(found.count(json.dumps(text, ensure_ascii=False)[1:-1]), 2, f'{name}, {encoding}: {ascii(found)[:300]}')

    def test_rendered_xml_is_read_back(self):
        value = {'item': [text for _, text in texts()]}
        for encoding in ('UTF-8', 'UTF-16', 'ISO-8859-1', 'US-ASCII'):
            result = execute_format('xml', 'render', {'rootElement': 'order', 'encoding': encoding}, value)
            read = etree.fromstring(first_text(result).encode('utf-8') if not first_text(result).startswith('<?xml') else
                                    first_text(result).split('?>', 1)[1].strip().encode('utf-8'))
            self.same(value['item'], [item.text for item in read.iter('item')], encoding)

    def test_delimited_columns(self):
        rows = [{'id': str(index), 'first': text, 'last': text[::-1]} for index, (_, text) in enumerate(texts())]
        for delimiter in (',', ';', '|', '\t', '||', '\U0001F339'):
            for line_ending in ('LF', 'CRLF'):
                with self.subTest(delimiter=ascii(delimiter), lines=line_ending):
                    text = execute_format('flat', 'render', {'delimiter': delimiter, 'lineSeparator': line_ending}, rows)['text']
                    output = execute_format('flat', 'parse', {'delimiter': delimiter, 'trimValues': False}, text)
                    self.same(rows, output['records'], 'text')
                    self.same(rows, execute_format('flat', 'parse', {'delimiter': delimiter, 'trimValues': False}, text.encode('utf-8'))['records'], 'bytes')
                    read = etree.fromstring(output['xml'].encode('utf-8'))
                    self.same([row['first'] for row in rows], [item.text for item in read.iter('first')], 'xml')

    def test_column_names(self):
        names = {name: sample for name, sample in SAMPLES.items() if name not in ('separators',)}
        record = {sample + suffix: sample for sample in names.values() for suffix in ('', ' name')}
        text = execute_format('flat', 'render', {}, [record])['text']
        output = execute_format('flat', 'parse', {}, text)
        self.same([record], output['records'], 'columns')
        elements = [item.tag for item in etree.fromstring(output['xml'].encode('utf-8'))[0]]
        self.assertEqual(len(record), len(set(elements)), 'each column is its own XML element')
        words = {'größe': '1', '名前': '2', '住所': '3', '\U0001F339': '4'}
        output = execute_format('flat', 'parse', {}, execute_format('flat', 'render', {}, [words])['text'])
        self.same(words, {item.tag: item.text for item in etree.fromstring(output['xml'].encode('utf-8'))[0]}, 'element names')

    def test_fixed_width(self):
        options = {'format': 'fixed', 'fields': 'id,text,end', 'widths': '4,40,3', 'trimValues': False}
        rows = [{'id': str(index), 'text': text, 'end': 'END'} for index, (_, text) in enumerate(texts()) if '\n' not in text and len(text) <= 40]
        self.assertGreater(len(rows), 300)
        text = execute_format('flat', 'render', options, rows)['text']
        self.same(rows, execute_format('flat', 'parse', {**options, 'header': False}, text)['records'], 'fixed')

    def test_text_is_never_cut_inside_an_emoji(self):
        for name, sample in SAMPLES.items():
            if name in ('flags', 'accents', 'Hindi', 'Arabic', 'rare Han', 'smart quotes', 'spaces', 'separators', 'private use', 'BOM inside', 'arrows'): continue
            for width in range(3, 3 + len(sample)):
                self.same('abc', cut_text('abc' + sample, width), name)
            self.same('abc' + sample, cut_text('abc' + sample + 'd', 3 + len(sample)), name)
        self.assertEqual('\U0001F1EE\U0001F1F3', cut_text(SAMPLES['flags'], 3))
        self.assertEqual('abcd', cut_text('abcdef', 4))

    def test_every_character_of_unicode(self):
        everything = ''.join(EVERY)
        self.assertGreater(len(everything), 1_100_000)
        blocks = [everything[start:start + 65_536] for start in range(0, len(everything), 65_536)]
        rendered = first_text(json_text({'all': blocks}))
        self.same({'all': blocks}, json_value(rendered), 'json')
        records = [{'n': str(index), 'v': block} for index, block in enumerate(blocks)]
        text = execute_format('flat', 'render', {}, records)['text']
        output = execute_format('flat', 'parse', {'trimValues': False}, text)
        self.same(records, output['records'], 'csv')
        self.same(blocks, [item.text for item in etree.fromstring(output['xml'].encode('utf-8')).iter('v')], 'csv xml')
        xml = first_text(execute_format('xml', 'render', {'rootElement': 'r'}, {'v': blocks}))
        self.same(blocks, [item.text for item in etree.fromstring(xml.split('?>', 1)[-1].strip().encode('utf-8')).iter('v')], 'xml')
        self.same({'out': everything}, flow([{'target': 'out', 'source': '${Start.v}'}], {'v': everything}, {'out': {'type': 'string'}}), 'mapping')

    def test_mapped_constants_functions_and_loops(self):
        string = {'type': 'string'}
        rows = [{'v': text} for _, text in texts()]
        item = {'type': 'object', 'properties': {'same': string, 'joined': string, 'length': {'type': 'integer'}, 'tail': string}}
        output = flow([
            {'target': 'out', 'operator': 'for-each', 'select': '${Start.rows}', 'source': '${Start.rows}'},
            {'target': 'out.same', 'source': './v'}, {'target': 'out.joined', 'source': 'concat("\U0001F339", ./v, "\U0001F600")'},
            {'target': 'out.length', 'source': 'string-length(./v)'}, {'target': 'out.tail', 'source': 'substring(concat("ab", ./v), 3)'},
        ], {'rows': rows}, {'out': {'type': 'array', 'items': item}})['out']
        for (name, text), row in zip(texts(), output, strict=True):
            self.same({'same': text, 'joined': '\U0001F339' + text + '\U0001F600', 'length': len(text), 'tail': text}, row, name)
        for name, sample in SAMPLES.items():
            constant = json.dumps('a' + sample + 'b', ensure_ascii=False)
            self.same({'out': 'a' + sample + 'b'}, flow([{'target': 'out', 'source': constant}], {}, {'out': string}), name)


if __name__ == '__main__':
    unittest.main()
