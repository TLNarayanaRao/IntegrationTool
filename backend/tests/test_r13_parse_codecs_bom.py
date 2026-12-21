"""R13 parse audit: byte-order marks in payload transcoding, decompression and Kafka JSON."""
import base64
import gzip
import unittest

from app.kafka_payload import decode_kafka_value
from app.payload_codecs import PayloadCodecError, execute


def b64(data):
    return base64.b64encode(data).decode()


class PayloadBomTests(unittest.TestCase):
    def test_utf8_bom_converts_to_single_byte_encoding(self):
        # The BOM used to become U+FEFF text, which ISO-8859-1 cannot represent.
        result = execute('transcode_payload_text', {'sourceEncoding': 'UTF-8', 'targetEncoding': 'ISO-8859-1'},
                         b64('\ufeffcafé'.encode('utf-8')))
        self.assertEqual((result['text'], base64.b64decode(result['binaryContent'])), ('café', b'caf\xe9'))

    def test_utf16_bom_is_not_text(self):
        result = execute('transcode_payload_text', {'sourceEncoding': 'UTF-16LE', 'targetEncoding': 'UTF-8'},
                         b64('\ufeffid'.encode('utf-16-le')))
        self.assertEqual(result['text'], 'id')
        self.assertEqual(base64.b64decode(result['binaryContent']), b'id')

    def test_only_a_leading_bom_is_removed(self):
        result = execute('transcode_payload_text', {}, b64('a\ufeffb'.encode('utf-8')))
        self.assertEqual(result['text'], 'a\ufeffb')

    def test_decompressed_text_drops_bom_but_bytes_are_unchanged(self):
        data = '\ufeffhi'.encode('utf-8')
        result = execute('decompress_payload', {'payloadResultFormat': 'Text'}, b64(gzip.compress(data)))
        self.assertEqual(result['text'], 'hi')
        self.assertEqual(base64.b64decode(result['binaryContent']), data)

    def test_invalid_text_still_reports_byte(self):
        with self.assertRaises(PayloadCodecError) as caught:
            execute('transcode_payload_text', {}, b64(b'ab\xff'))
        self.assertIn('at byte 3', str(caught.exception))

    def test_kafka_json_accepts_utf8_bom(self):
        self.assertEqual(decode_kafka_value('\ufeff{"a":1.10}'.encode('utf-8'), 'JSON'), {'a': 1.1})


if __name__ == '__main__':
    unittest.main()
