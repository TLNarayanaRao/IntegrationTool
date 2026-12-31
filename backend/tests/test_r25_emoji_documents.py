"""Emojis in Excel, Avro, Protobuf, YAML, streamed files, XSLT, checkpoints and the XML character setting."""
import json
import tempfile
import unittest
from pathlib import Path

from app import protobuf_grpc
from app.data_formats import DataFormats, execute_format
from app.excel_activity import read_excel, write_excel
from app.faults import MinaFault
from test_copybook_protobuf import _descriptor_set
from test_r25_emoji_formats import SAMPLES, first_text, texts

ALL = [text for _, text in texts()]


class EmojiDocumentTests(unittest.TestCase):
    def same(self, expected, actual):
        if expected == actual: return
        if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
            expected, actual = next((left, right) for left, right in zip(expected, actual) if left != right)
        self.fail(f'{ascii(expected)[:300]} became {ascii(actual)[:300]}')

    def test_excel_cells_headers_and_sheet_names(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'orders \U0001F339.xlsx'
            rows = [{'\U0001F339 name': text, 'größe': str(index)} for index, text in enumerate(ALL)]
            write_excel({'outputMode': 'file', 'filePath': str(path), 'sheetName': 'Rose \U0001F339'}, rows)
            sheet = read_excel({'filePath': str(path), 'sheetName': 'Rose \U0001F339'})['sheets'][0]
            self.same(rows, sheet['rows'])

    def test_avro(self):
        schema = {'type': 'record', 'name': 'Order', 'fields': [{'name': 'text', 'type': 'string'}, {'name': 'map', 'type': {'type': 'map', 'values': 'string'}}]}
        records = [{'text': text, 'map': {text: text}} for text in ALL]
        for codec in ('null', 'deflate'):
            rendered = DataFormats().run_format('avro', 'render', {'avroSchema': json.dumps(schema), 'avroCodec': codec}, {'last': records})
            self.same(records, DataFormats().run_format('avro', 'parse', {}, {'last': rendered})['value'])

    def test_protobuf(self):
        cfg = {'descriptorSet': _descriptor_set(), 'messageType': 'acme.orders.v1.Order'}
        rendered = protobuf_grpc.execute('protobuf_render', cfg, {'order_id': '\U0001F339', 'tags': ALL})
        message = protobuf_grpc.execute('protobuf_parse', cfg, rendered['payload'])['message']
        self.assertEqual('\U0001F339', message['order_id'])
        self.same(ALL, message['tags'])

    def test_streamed_file_in_small_batches(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target, back = (Path(folder) / name for name in ('in \U0001F339.jsonl', 'out.csv', 'back.jsonl'))
            rows = [{'id': str(index), 'text': text} for index, text in enumerate(ALL)]
            source.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8', newline='')
            options = {'streaming': True, 'streamBatchSize': 7, 'fields': 'id,text', 'trimValues': False}
            execute_format('flat', 'render', {**options, 'streamInputFile': str(source), 'streamOutputFile': str(target)}, {})
            execute_format('flat', 'parse', {**options, 'fileName': str(target), 'inputSource': 'File path', 'streamOutputFile': str(back)}, {})
            self.same(rows, [json.loads(line) for line in back.read_text(encoding='utf-8').split('\n') if line])

    def test_characters_xml_does_not_allow(self):
        for name, sample in SAMPLES.items():
            text = f'{sample}\x01{sample}\x00'
            with self.subTest(name), self.assertRaisesRegex(MinaFault, r'U\+0001'):
                execute_format('xml', 'render', {'rootElement': 'order'}, {'note': text})
            for options in ({'invalidCharacters': 'Escape'}, {'formatOptions': {'invalidCharacters': 'Escape'}}):  # Configuration and Input
                rendered = first_text(execute_format('xml', 'render', {'rootElement': 'order', **options}, {'note': text}))
                parsed = execute_format('xml', 'parse', options, rendered)
                self.assertIn(json.dumps(text, ensure_ascii=False), json.dumps(parsed, ensure_ascii=False, default=str), name)


if __name__ == '__main__':
    unittest.main()
