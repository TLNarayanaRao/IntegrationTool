"""R13 parse audit: Parse Email (offline MIME) regressions."""
import base64
import json
import random
import time
import unittest

from app import email_connectors
from app.faults import RuntimeFault


def parse(payload, **cfg):
    return email_connectors.execute('email_parse', cfg, payload)


RAW_UTF8 = ('From: "Zo\u00eb" <z@example.test>\r\nTo: J\u00fcrgen <j@example.test>\r\nSubject: =?utf-8?q?Caf=C3=A9?=\r\n'
            'Message-ID: <m1@example.test>\r\nContent-Type: text/plain; charset=utf-8\r\n'
            'Content-Transfer-Encoding: 8bit\r\n\r\nH\u00e9llo\r\n')

MULTIPART = ('From: a@example.test\r\nSubject: t\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary="B"\r\n\r\n'
             '--B\r\nContent-Type: text/plain\r\n\r\nbody\r\n'
             '--B\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename*=utf-8\'\'r%C3%A9.pdf\r\n'
             'Content-Transfer-Encoding: base64\r\n\r\nJVBERi0x\r\n--B--\r\n')


class EmailParseRegressions(unittest.TestCase):
    def test_raw_utf8_display_names_are_text_not_surrogates(self):
        result = parse(RAW_UTF8)
        self.assertEqual((result['from']['name'], result['to'][0]['name'], result['text'].strip()), ('Zoë', 'Jürgen', 'Héllo'))
        # The whole result must be serializable as UTF-8 JSON.
        json.dumps(result, ensure_ascii=False).encode('utf-8')

    def test_byte_order_mark_is_ignored(self):
        self.assertEqual(parse('\ufeff' + RAW_UTF8)['messageId'], '<m1@example.test>')
        self.assertEqual(parse(b'\xef\xbb\xbf' + RAW_UTF8.encode('utf-8'))['subject'], 'Café')

    def test_read_file_output_and_attachment_objects_are_accepted(self):
        self.assertEqual(parse({'content': RAW_UTF8})['subject'], 'Café')
        forwarded = ('From: a@example.test\r\nContent-Type: multipart/mixed; boundary=Q\r\n\r\n--Q\r\n'
                     'Content-Type: text/plain\r\n\r\nsee attached\r\n--Q\r\nContent-Type: message/rfc822\r\n\r\n'
                     + RAW_UTF8 + '\r\n--Q--\r\n')
        attachment = parse(forwarded)['attachments'][0]
        # The attached message keeps its raw UTF-8 headers (no unknown-8bit re-encoding) ...
        self.assertIn('Zoë'.encode('utf-8'), base64.b64decode(attachment['contentBase64']))
        # ... and the attachment object itself can be parsed again.
        self.assertEqual(parse(attachment)['from']['name'], 'Zoë')

    def test_malformed_mime_parameters_never_escape_as_raw_errors(self):
        bad = MULTIPART.encode().replace(b"utf-8''", b"utf\x008''")
        self.assertEqual(parse(bad)['attachmentCount'], 1)
        random.seed(13)
        for _ in range(1500):
            data = bytearray(MULTIPART.encode())
            for _ in range(random.randint(1, 8)):
                data[random.randrange(len(data))] = random.randrange(256)
            try:
                parse(bytes(data))
            except RuntimeFault as fault:
                self.assertEqual(fault.fault_type, 'VALIDATION')

    def test_existing_fault_codes_are_unchanged(self):
        for payload, code in (('', 'EMPTY_MESSAGE'), ('just text', 'NOT_A_MESSAGE'), ({'a': 1}, 'MISSING_MESSAGE')):
            with self.subTest(code=code), self.assertRaises(RuntimeFault) as caught:
                parse(payload)
            self.assertEqual((caught.exception.fault_type, caught.exception.code), ('VALIDATION', code))

    def test_large_body_stays_fast(self):
        body = ('From: a@example.test\r\nContent-Type: text/plain\r\nContent-Transfer-Encoding: base64\r\n\r\n'
                + base64.encodebytes(b'x' * 15_000_000).decode())
        started = time.perf_counter()
        self.assertEqual(len(parse(body)['text']), 15_000_000)
        self.assertLess(time.perf_counter() - started, 8.0)


if __name__ == '__main__':
    unittest.main()
