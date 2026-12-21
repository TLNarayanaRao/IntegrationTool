"""R13 parse audit: Avro parse limits against tiny payloads that expand without bound."""
import base64
import io
import unittest
from unittest import mock

import fastavro

from app import avro_activity
from app.avro_activity import run_avro
from app.faults import MinaFault


def zigzag(number):
    number = (number << 1) ^ (number >> 63)
    out = bytearray()
    while True:
        byte, number = number & 0x7F, number >> 7
        out.append(byte | 0x80 if number else byte)
        if not number:
            return bytes(out)


def parse(data, **config):
    return run_avro('parse', {'avroBytes': base64.b64encode(data).decode(), **config}, {'last': None})


def container(schema, records, codec='null'):
    stream = io.BytesIO()
    fastavro.writer(stream, schema, records, codec=codec)
    return stream.getvalue()


class AvroLimitTests(unittest.TestCase):
    def test_zero_byte_array_items_are_rejected_before_decoding(self):
        # Ten bytes declaring 50 million nulls took ~20 s and ~400 MB before the fix.
        data = zigzag(50_000_000) + zigzag(0)
        for schema in ({'type': 'array', 'items': 'null'},
                       {'type': 'array', 'items': {'type': 'record', 'name': 'Empty', 'fields': []}},
                       {'type': 'record', 'name': 'Outer', 'fields': [
                           {'name': 'm', 'type': {'type': 'record', 'name': 'Marker', 'fields': [{'name': 'n', 'type': 'null'}]}},
                           {'name': 'list', 'type': {'type': 'array', 'items': 'Marker'}}]}):
            with self.assertRaises(MinaFault) as caught:
                parse(data, avroMode='datum', avroSchema=schema)
            self.assertEqual(caught.exception.fault_type, 'AvroParseException')
            self.assertIn('zero-byte items', str(caught.exception))

    def test_embedded_container_schema_is_checked(self):
        schema = {'type': 'record', 'name': 'R', 'fields': [{'name': 'x', 'type': {'type': 'array', 'items': 'null'}}]}
        with self.assertRaises(MinaFault) as caught:
            parse(container(schema, [{'x': [None]}]))
        self.assertIn('zero-byte items', str(caught.exception))

    def test_ordinary_arrays_and_recursive_schemas_still_parse(self):
        schema = {'type': 'record', 'name': 'Node', 'fields': [
            {'name': 'id', 'type': 'long'}, {'name': 'tags', 'type': {'type': 'array', 'items': 'string'}},
            {'name': 'children', 'type': {'type': 'array', 'items': 'Node'}},
            {'name': 'maybe', 'type': {'type': 'array', 'items': ['null', 'int']}}]}
        value = {'id': 1, 'tags': ['a'], 'children': [{'id': 2, 'tags': [], 'children': [], 'maybe': []}], 'maybe': [None, 3]}
        self.assertEqual(parse(container(schema, [value], 'deflate'))['value'], [value])

    def test_decompressed_container_size_is_bounded(self):
        schema = {'type': 'record', 'name': 'S', 'fields': [{'name': 's', 'type': 'string'}]}
        data = container(schema, [{'s': 'a' * 200_000}], 'deflate')
        self.assertLess(len(data), 2000)
        with mock.patch.object(avro_activity, 'MAX_DECODED_BYTES', 100_000):
            with self.assertRaises(MinaFault) as caught:
                parse(data)
        self.assertIn('Decompressed Avro container exceeds', str(caught.exception))
        self.assertEqual(parse(data)['value'][0]['s'], 'a' * 200_000)

    def test_record_count_is_checked_from_block_headers(self):
        schema = {'type': 'record', 'name': 'T', 'fields': [{'name': 'i', 'type': 'int'}]}
        data = container(schema, [{'i': i} for i in range(20)])
        with mock.patch.object(avro_activity, 'MAX_RECORDS', 10):
            with self.assertRaises(MinaFault) as caught:
                parse(data)
        self.assertIn('exceeds 100,000 records', str(caught.exception))

    def test_truncated_container_reports_parse_fault(self):
        schema = {'type': 'record', 'name': 'T', 'fields': [{'name': 'i', 'type': 'int'}]}
        data = container(schema, [{'i': 1}])
        with self.assertRaises(MinaFault) as caught:
            parse(data[:-20])
        self.assertEqual(caught.exception.fault_type, 'AvroParseException')


if __name__ == '__main__':
    unittest.main()
