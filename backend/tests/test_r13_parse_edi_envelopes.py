"""R13 parse audit: X12/EDIFACT parse, render and acknowledgement regressions."""
import time
import unittest

from app import edi, edi_ack
from app.trading_partner import TradingPartnerError, execute


def isa(control='000000001'):
    fields = ['ISA', '00', ' ' * 10, '00', ' ' * 10, 'ZZ', 'SENDER'.ljust(15), 'ZZ', 'RECEIVER'.ljust(15),
              '240101', '1200', 'U', '00401', control, '0', 'P']
    return '*'.join(fields) + '*:~'


def x12(count=2, newline=''):
    parts = [isa() + newline, 'GS*PO*S*R*20240101*1200*1*X*004010~' + newline]
    for index in range(count):
        number = str(index + 1).zfill(4)
        parts.append(f'ST*850*{number}~{newline}BEG*00*SA*PO{index}**20240101~{newline}'
                     f'PO1*1*10*EA*9.5**VP*X~{newline}SE*4*{number}~{newline}')
    parts.append(f'GE*{count}*1~{newline}IEA*1*000000001~{newline}')
    return ''.join(parts)


def edifact(count=2):
    body = ''.join(f"UNH+M{index}+ORDERS:D:96A:UN'BGM+220+PO?+{index}+9'UNT+3+M{index}'" for index in range(count))
    return "UNA:+.? 'UNB+UNOC:3+SENDER:ZZ+RECEIVER:ZZ+240101:1200+REF1'" + body + f"UNZ+{count}+REF1'"


class EdiInputTolerance(unittest.TestCase):
    def test_utf8_bom_text_and_bytes_are_ignored(self):
        expected = edi.parse(x12())
        self.assertEqual(edi.parse('\ufeff' + x12()), expected)
        self.assertEqual(edi.parse(('\ufeff' + x12()).encode('utf-8')), expected)

    def test_trailing_padding_after_final_terminator_is_ignored(self):
        self.assertEqual(edi.parse(x12() + '  \r\n\r\n')['controlNumber'], '000000001')

    def test_file_and_http_output_objects_are_unwrapped(self):
        for key in ('text', 'content', 'body'):
            with self.subTest(key=key):
                self.assertEqual(execute('edi_parse', {}, {key: x12()})['format'], 'x12')
        # A rendered document parses again through its text field.
        rendered = execute('edi_render', {}, edi.parse(edifact()))
        self.assertEqual(execute('edi_parse', {}, rendered)['transactions'][1]['controlNumber'], 'M1')

    def test_release_escapes_survive_parse_and_render(self):
        parsed = edi.parse(edifact())
        self.assertEqual(parsed['segments'][2]['elements'][1], 'PO?+0')
        self.assertEqual(edi.render(parsed)['text'], edifact())

    def test_render_accepts_mapped_numbers_and_null_elements(self):
        document = edi.parse(x12(1))
        document['segments'][3]['elements'][1] = 10
        document['segments'][3]['elements'][3] = None
        self.assertEqual(edi.render(document)['segments'][3]['elements'][:4], ['00', '10', 'PO0', ''])


class EdiErrorPositions(unittest.TestCase):
    def assertFault(self, payload, *fragments, **config):
        with self.assertRaises(TradingPartnerError) as caught:
            execute('edi_parse', config, payload)
        self.assertEqual(caught.exception.fault_type, 'TradingPartnerException')
        for fragment in fragments:
            self.assertIn(fragment, str(caught.exception))
        return str(caught.exception)

    def test_segment_errors_name_position_and_tag(self):
        self.assertFault(x12(3).replace('BEG*00', 'beg*00', 1), "Invalid EDI segment tag 'beg'", '(segment 4)')
        self.assertFault(x12(3).replace('SE*4*0002', 'SE*5*0002'), "declared '5', found 4", '(segment 10 SE)')
        self.assertFault(x12(2).replace('GE*2*1', 'GE*3*1'), 'GE count', '(segment 11 GE)')
        self.assertFault(x12(1).replace('IEA*1*000000001', 'IEA*1*000000002'),
                         "expected '000000001', found '000000002'", 'IEA)')
        self.assertFault(x12(2), 'missing required segments: N1', '(segment 3 ST)',
                         transactionRules={'850': {'requiredSegments': ['N1']}})

    def test_concatenated_interchanges_are_reported_clearly(self):
        self.assertFault(x12(1) + x12(1), 'only one EDI interchange per payload', 'IEA)')

    def test_invalid_character_reports_offset(self):
        self.assertFault(x12(1).replace('PO0', 'P\tO'), 'U+0009', 'line 1')
        self.assertIn('P\u20acO', str(edi.parse(x12(1).replace('PO0', 'P\u20acO'))['segments']))

    def test_missing_input_and_render_errors_are_specific(self):
        self.assertFault(None, 'not an empty value')
        self.assertFault({'unexpected': 1}, 'not dict')
        document = edi.parse(x12(1))
        document['segments'][2]['elements'][0] = 'A*B'
        with self.assertRaisesRegex(ValueError, r'ST01 contains an unescaped delimiter \(segment 3\)'):
            edi.render(document)
        document['segments'][2]['elements'][0] = {'nested': True}
        with self.assertRaisesRegex(ValueError, 'ST01 must be text or a finite number'):
            edi.render(document)


class EdiAcknowledgements(unittest.TestCase):
    def test_997_and_contrl_round_trip_after_changes(self):
        ack = edi_ack.generate(x12(2), {'ackInterchangeControl': '000000005', 'ackGroupControl': '7',
                                        'ackTimestamp': '2024-01-01T00:00:00Z'})
        result = edi_ack.read(ack['text'])
        self.assertEqual((result['ackType'], result['groups'][0]['accepted']), ('997', 2))
        contrl = edi_ack.generate(edifact(2), {'ackInterchangeControl': 'R5', 'ackTimestamp': '2024-01-01T00:00:00Z'})
        self.assertEqual([item['controlNumber'] for item in edi_ack.read(contrl['text'])['transactions']], ['M0', 'M1'])


class EdiPerformance(unittest.TestCase):
    def test_large_interchanges_parse_and_render_quickly(self):
        # 48k segments; was ~0.4 s (EDIFACT, per-character release scan) and
        # now ~0.25 s. The bound is generous for slow CI machines.
        for text in (x12(12000), edifact(16000)):
            started = time.perf_counter()
            parsed = edi.parse(text)
            self.assertEqual(edi.render(parsed)['text'], text)
            self.assertLess(time.perf_counter() - started, 6.0)


if __name__ == '__main__':
    unittest.main()
