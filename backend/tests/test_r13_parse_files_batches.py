"""R13 parse audit: file batch readers (JSON array lexer, errors, decimals, XML scopes, speed)."""
from decimal import Decimal
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from app.file_batches import FileBatchReadError, _json_array, read_file_batch


class _ChunkedSource:
    """Feeds the JSON array lexer fixed-size chunks to exercise every boundary."""

    def __init__(self, data, size):
        self.data, self.size, self.position = data, size, 0

    def read(self, _size, *, line=False):
        chunk = self.data[self.position:self.position + self.size]
        self.position += len(chunk)
        return chunk


def drain(path, operation, **config):
    cursors, records = {}, []
    while True:
        result = read_file_batch(operation, {'path': str(path), **config}, cursors, 'reader')
        records.extend(result['records'])
        if result['endOfFile']:
            return records


class JsonArrayLexerTests(unittest.TestCase):
    def test_every_chunk_boundary_matches_json_loads(self):
        generator = random.Random(13)
        alphabet = ['a', '"', '\\', ',', ']', '[', '{', '}', ' ', '☃', '\n', 'é']
        values = []
        for index in range(40):
            text = ''.join(generator.choice(alphabet) for _ in range(generator.randint(0, 12)))
            values.append({'k\\"' + str(index): text, 'n': [text, {'deep': [text]}]} if index % 3 else text)
        data = json.dumps(values, ensure_ascii=False, indent=1).encode('utf-8')
        for size in (1, 2, 3, 5, 7, 64):
            # Real reads are 64 KiB, so a UTF-8 BOM always arrives whole in the first chunk.
            source = data if size < 3 else b'\xef\xbb\xbf' + data
            parsed = [value for value, _ in _json_array(_ChunkedSource(source, size), 1024 * 1024)]
            self.assertEqual(parsed, values, size)

    def test_escaped_backslash_before_chunk_boundary(self):
        # A string ending in an escaped backslash must not swallow its closing quote.
        values = ['a\\', 'b\\"c', '\\\\', '']
        data = json.dumps(values).encode()
        for size in range(1, len(data) + 1):
            self.assertEqual([value for value, _ in _json_array(_ChunkedSource(data, size), 4096)], values, size)

    def test_malformed_arrays_still_fail(self):
        for data in (b'[1,]', b'[,1]', b'[1 2]', b'[1', b'{"a":1}', b'[1] x', b'["open]'):
            with self.assertRaises(ValueError, msg=data):
                list(_json_array(_ChunkedSource(data, 3), 4096))


class FileBatchErrorTests(unittest.TestCase):
    def test_errors_name_the_failing_record_and_line(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'orders.csv'
            path.write_bytes(b'id,name\r\n1,a\r\n2,b\r\n3\r\n4,d\r\n')
            cursors = {}
            config = {'path': str(path), 'hasHeader': True, 'batchSize': 10}
            with self.assertRaises(FileBatchReadError) as caught:
                read_file_batch('read_batch_delimited', config, cursors, 'reader')
            self.assertIn('record 3', str(caught.exception))
            self.assertIn('line 4 has 1 columns; the header has 2', str(caught.exception))

            path.write_bytes(b'id,name\n1,"open\n')
            with self.assertRaises(FileBatchReadError) as caught:
                read_file_batch('read_batch_delimited', config, {}, 'reader')
            self.assertIn('Delimited line', str(caught.exception))

            path.write_bytes(b'[{"id":1},{"id":2},{"id":}]')
            with self.assertRaises(FileBatchReadError) as caught:
                read_file_batch('read_batch_json', {'path': str(path), 'batchSize': 10}, {}, 'reader')
            self.assertIn('record 3', str(caught.exception))

            path.write_bytes(b'a\nb\ncaf\xe9\n')
            with self.assertRaises(FileBatchReadError) as caught:
                read_file_batch('read_batch_text', {'path': str(path)}, {}, 'reader')
            self.assertIn('Invalid UTF-8 at byte offset 7', str(caught.exception))
            self.assertEqual(caught.exception.fault_type, 'FILE_BATCH_READ')

    def test_later_batch_reports_absolute_record_number(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'lines.jsonl'
            path.write_text('{"a":1}\n{"a":2}\n{"a":3}\n{bad}\n', encoding='utf-8')
            cursors = {}
            config = {'path': str(path), 'jsonLayout': 'JSON Lines', 'batchSize': 2}
            self.assertEqual(read_file_batch('read_batch_json', config, cursors, 'r')['count'], 2)
            with self.assertRaises(FileBatchReadError) as caught:
                read_file_batch('read_batch_json', config, cursors, 'r')
            self.assertIn('record 4 (batch starting at record 3)', str(caught.exception))


class FileBatchValueTests(unittest.TestCase):
    def test_json_batches_keep_exact_decimals_like_parse_json(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'amounts.json'
            path.write_text('[{"amount":12345678901234567.89,"rate":0.5,"big":123456789012345678901}]', encoding='utf-8')
            record = drain(path, 'read_batch_json')[0]
            self.assertEqual(record['amount'], Decimal('12345678901234567.89'))
            self.assertEqual((record['rate'], record['big']), (0.5, 123456789012345678901))
            path.write_text('{"amount":1.10}\n', encoding='utf-8')
            self.assertEqual(drain(path, 'read_batch_json', jsonLayout='JSON Lines'), [{'amount': 1.1}])

    def test_xml_records_keep_inherited_and_local_namespaces(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'orders.xml'
            path.write_text('<o:Orders xmlns:o="urn:o" xmlns="urn:d"><o:Order id="1"><Name xmlns:x="urn:x" x:a="v">A</Name>'
                            '<Empty/></o:Order><o:Order id="2"/></o:Orders>', encoding='utf-8')
            records = drain(path, 'read_batch_xml', recordElement='{urn:o}Order')
            self.assertEqual(records[0], '<o:Order xmlns:o="urn:o" xmlns="urn:d" id="1"><Name xmlns:x="urn:x" x:a="v">A</Name><Empty/></o:Order>')
            self.assertEqual(records[1], '<o:Order xmlns:o="urn:o" xmlns="urn:d" id="2"/>')

    def test_bom_crlf_quoted_newlines_and_header_only(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'data.csv'
            path.write_bytes('\ufeffid;note\r\n1;"a;b\r\n""c"""\r\n'.encode('utf-8'))
            self.assertEqual(drain(path, 'read_batch_delimited', delimiter=';', hasHeader=True),
                             [{'id': '1', 'note': 'a;b\r\n"c"'}])
            path.write_bytes(b'id,name\r\n')
            self.assertEqual(drain(path, 'read_batch_delimited', hasHeader=True), [])


class FileBatchPerformanceTests(unittest.TestCase):
    def test_large_json_and_xml_batches_stay_linear(self):
        with TemporaryDirectory() as directory:
            json_path, xml_path = Path(directory) / 'big.json', Path(directory) / 'big.xml'
            json_path.write_text(json.dumps([{'id': i, 'name': f'N "{i}"', 'tags': ['a', 'b\\c']} for i in range(50000)]), encoding='utf-8')
            xml_path.write_text('<a:R xmlns:a="urn:a">' + ''.join(f'<a:I n="{i}"><a:V>{i}</a:V></a:I>' for i in range(50000)) + '</a:R>', encoding='utf-8')
            started = time.perf_counter()
            self.assertEqual(len(drain(json_path, 'read_batch_json', batchSize=10000)), 50000)
            self.assertEqual(len(drain(xml_path, 'read_batch_xml', batchSize=10000)), 50000)
            # About 2 s on a developer laptop; the bound only catches quadratic regressions.
            self.assertLess(time.perf_counter() - started, 30)


if __name__ == '__main__':
    unittest.main()
