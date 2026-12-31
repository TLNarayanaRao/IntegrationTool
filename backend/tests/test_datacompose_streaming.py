"""DataCompose audit: streamed mapping equals record-by-record mapping."""
import json
import tempfile
import tracemalloc
import unittest
from decimal import Decimal
from pathlib import Path

from app.json_exact import loads_exact
from app.mapper import execute
from app.transform_engine import execute_activity

RULES = [{'target': 'id', 'source': '${input.id}'},
         {'target': 'amount', 'source': '${input.amount}'},
         {'target': 'gross', 'source': 'multiply(${input.amount}, 1.2)'},
         {'target': 'tags', 'source': '${input.tags}'}]


def stream(directory, records, input_format, output_format, measure=None):
    source = Path(directory) / f'in.{input_format}'
    target = Path(directory) / f'out.{output_format}'
    with source.open('w', encoding='utf-8') as file:
        if input_format == 'jsonl':
            for record in records: file.write(record + '\n')
        else:
            file.write('[' + ','.join(records) + ']')
    if measure: measure()
    config = {'mappings': RULES, 'streamEnabled': True, 'streamInputFile': str(source), 'streamOutputFile': str(target),
              'streamInputFormat': input_format, 'streamOutputFormat': output_format}
    result = execute_activity(config, None, kind='mapper')
    if measure: return result['output'], tracemalloc.get_traced_memory()[1]
    return result['output'], target.read_text(encoding='utf-8')


class StreamingParityTests(unittest.TestCase):
    records = ['{"id": 1, "amount": 12345678901234567.89, "tags": ["a"]}',
               '{"id": 2, "amount": 0.1, "tags": []}',
               '{"id": 3, "amount": 19.99, "tags": [{"k": "ü"}]}']

    def expected(self):
        return [execute({'input': record, 'last': record, **record}, RULES)
                for record in (loads_exact(text) for text in self.records)]

    def test_json_and_jsonl_streams_keep_exact_amounts_like_unstreamed_mapping(self):
        expected = self.expected()
        self.assertEqual(expected[0]['amount'], Decimal('12345678901234567.89'))
        for input_format in ('jsonl', 'json'):
            with self.subTest(input_format=input_format), tempfile.TemporaryDirectory() as directory:
                summary, text = stream(directory, self.records, input_format, 'jsonl')
                self.assertEqual(summary['recordsWritten'], 3)
                self.assertEqual([loads_exact(line) for line in text.splitlines()], expected)
                self.assertIn('"amount":12345678901234567.89', text)

    def test_csv_stream_writes_nested_values_as_json(self):
        with tempfile.TemporaryDirectory() as directory:
            _, text = stream(directory, self.records, 'jsonl', 'csv')
        lines = text.splitlines()
        self.assertEqual(lines[0], 'id,amount,gross,tags')
        self.assertEqual(lines[1], '1,12345678901234567.89,14814814681481481.468,"[""a""]"')
        self.assertEqual(lines[3], '3,19.99,23.988,"[{""k"":""ü""}]"')

    def test_memory_stays_bounded_for_large_streams(self):
        record = json.dumps({'id': 1, 'amount': 10.5, 'tags': ['x' * 200]})
        peaks = {}
        with tempfile.TemporaryDirectory() as directory:
            stream(directory, [record] * 50, 'jsonl', 'jsonl')  # warm caches and imports
            for count in (1500, 6000):
                try:
                    summary, peaks[count] = stream(directory, [record] * count, 'jsonl', 'jsonl', measure=tracemalloc.start)
                finally:
                    tracemalloc.stop()
                self.assertEqual(summary['recordsWritten'], count)
        # Four times the records (about 1.5 MB of input) must not need more memory.
        self.assertLess(peaks[6000], peaks[1500] * 1.5 + 256 * 1024, peaks)
        # How much garbage waits for the collector differs per Python release.
        self.assertLess(peaks[6000], 5 * 1024 * 1024, peaks)


if __name__ == '__main__':
    unittest.main()
