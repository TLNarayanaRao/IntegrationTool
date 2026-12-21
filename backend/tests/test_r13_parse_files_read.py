"""R13 parse audit: Read File text decoding keeps the file's characters exactly."""
import gzip
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.file_operations import decode_text, file_activity


class ReadFileTextTests(unittest.TestCase):
    def read(self, data, **config):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'input.txt'
            path.write_bytes(data)
            return file_activity('read', {'path': str(path), **config}, None)

    def test_line_endings_are_preserved(self):
        # Universal-newline translation used to turn CRLF and lone CR into LF.
        result = self.read(b'a,b\r\n1,"x\r\ny"\r2\n')
        self.assertEqual(result['content'], 'a,b\r\n1,"x\r\ny"\r2\n')
        self.assertEqual(result['textContent'], result['content'])

    def test_byte_order_marks_are_removed_for_unicode_encodings(self):
        self.assertEqual(self.read('\ufeffid\r\n'.encode('utf-8'))['content'], 'id\r\n')
        self.assertEqual(self.read('id'.encode('utf-16'), encoding='UTF-16')['content'], 'id')
        self.assertEqual(self.read('caf\u00e9'.encode('latin-1'), encoding='ISO-8859-1')['content'], 'café')

    def test_gzip_text_uses_the_same_decoder(self):
        self.assertEqual(self.read(gzip.compress('\ufeffa\r\nb'.encode()), compression='GZip')['content'], 'a\r\nb')

    def test_decoding_errors_are_value_errors_with_offsets(self):
        with self.assertRaises(ValueError) as caught:
            self.read(b'abc\xe9')
        self.assertIs(type(caught.exception), ValueError)
        self.assertIn('not valid utf-8 text at byte offset 3', str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            decode_text(b'x', 'no-such-codec')
        self.assertIs(type(caught.exception), ValueError)
        self.assertIn('Unsupported text encoding', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
