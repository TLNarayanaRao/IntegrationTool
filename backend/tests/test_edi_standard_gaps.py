"""EDI activities against the X12 and UN/EDIFACT envelope standards (gaps found in the December 2026 audit)."""
import unittest

from app import edi, edi_ack
from app.trading_partner import execute

ISA4 = 'ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *250101*1230*U*00401*000000001*1*P*>~'
ISA5 = 'ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *250101*1230*^*00501*000000001*0*T*:~'
GROUP4 = 'GS*PO*SENDER*RECEIVER*20250101*1230*1*X*004010~ST*850*0001~BEG*00*NE*TEST-1~SE*3*0001~GE*1*1~IEA*1*000000001~'
X12 = ISA4 + GROUP4
X12_5010 = ISA5 + GROUP4.replace('004010', '005010X220A1').replace('ST*850*0001', 'ST*850*0001*005010X220A1') \
    .replace('BEG*00*NE*TEST-1', 'BEG*00*NE*TEST-1^TEST-2')
EDIFACT = ("UNA:+.? 'UNB+UNOC:3+SENDER:14+RECEIVER:14+250101:1230+REF1++APP++++1'"
           "UNH+1+ORDERS:D:96A:UN'FTX+AAI+++A?+B?'C:D'UNT+3+1'UNZ+1+REF1'")
NOW = '2026-01-01T00:00:00Z'


class SeparatorTests(unittest.TestCase):
    def test_line_break_segment_terminators(self):
        for text in (X12.replace('~', '\n'), X12.replace('~', '\r\n'), X12.replace('~', '\r\n') + '\r\n\r\n'):
            with self.subTest(text=repr(text[100:110])):
                parsed = edi.parse(text)
                self.assertEqual([item['type'] for item in parsed['transactions']], ['850'])
                self.assertEqual(parsed['segments'][3]['elements'], ['00', 'NE', 'TEST-1'])
        edifact = EDIFACT.replace("?'", '\x00').replace("'", '\n').replace('\x00', "?'")
        parsed = edi.parse(edifact.replace("UNA:+.? \n", "UNA:+.? \n", 1))
        self.assertEqual(parsed['separators']['segment'], '\n')

    def test_una_space_means_no_release_character(self):
        parsed = edi.parse("UNA:+.  'UNB+UNOC:3+S+R+250101:1230+1'UNH+1+ORDERS:D:96A:UN'FTX+AAI+++50?'UNT+3+1'UNZ+1+1'")
        self.assertEqual(parsed['separators']['release'], '')
        self.assertEqual(parsed['segments'][2]['elements'][-1], '50?')

    def test_syntax_level_b_information_separators(self):
        text = 'UNB\x1dUNOB\x1f3\x1dS\x1dR\x1d250101\x1f1230\x1d1\x1cUNH\x1d1\x1dORDERS\x1fD\x1f96A\x1fUN\x1cUNT\x1d2\x1d1\x1cUNZ\x1d1\x1d1\x1c'
        parsed = edi.parse(text)
        self.assertEqual((parsed['separators']['element'], parsed['separators']['segment']), ('\x1d', '\x1c'))
        self.assertEqual(parsed['transactions'][0]['type'], 'ORDERS')
        with self.assertRaisesRegex(ValueError, 'U\\+001E'):
            edi.parse(X12.replace('TEST-1', 'TEST\x1e1'))

    def test_repetition_separator_and_envelope_details(self):
        parsed = edi.parse(X12_5010)
        self.assertEqual(parsed['separators']['repetition'], '^')
        self.assertEqual(parsed['envelope'], {'version': '00501', 'senderQualifier': 'ZZ', 'receiverQualifier': 'ZZ',
                                              'date': '250101', 'time': '1230', 'acknowledgementRequested': False,
                                              'usageIndicator': 'T', 'test': True})
        self.assertEqual(parsed['transactions'][0]['version'], '005010X220A1')
        self.assertEqual(parsed['transactions'][0]['functionalIdentifier'], 'PO')
        self.assertEqual(edi.parse(X12)['separators']['repetition'], '', 'ISA11 is the standards identifier before 00402')
        envelope = edi.parse(EDIFACT)['envelope']
        self.assertEqual((envelope['syntaxIdentifier'], envelope['syntaxVersion'], envelope['senderQualifier'],
                          envelope['applicationReference'], envelope['test']), ('UNOC', '3', '14', 'APP', True))
        self.assertEqual(edi.parse(EDIFACT)['transactions'][0]['version'], 'D:96A:UN')
        self.assertEqual(edi.parse(EDIFACT.replace("UNA:+.? '", '').replace('UNOC:3', 'UNOC:4'))['separators']['repetition'], '*')

    def test_envelope_control_number_syntax(self):
        cases = {'ISA13': X12.replace('000000001', '00000000A'), 'ISA14': X12.replace('*1*P*>', '*2*P*>'),
                 'ISA15': X12.replace('*1*P*>', '*1*X*>'), 'GS06': X12.replace('*1*X*004010', '*A1*X*004010').replace('GE*1*1', 'GE*1*A1'),
                 'ST02': X12.replace('850*0001', '850*001').replace('SE*3*0001', 'SE*3*001')}
        for label, text in cases.items():
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, label):
                edi.parse(text)


class InterchangeAcknowledgementTests(unittest.TestCase):
    TA1 = 'TA1*000000007*250101*1230*A*000~'

    def test_ta1_only_and_before_the_first_group(self):
        only = edi.parse(ISA4 + self.TA1 + 'IEA*0*000000001~')
        self.assertEqual(only['transactions'], [])
        self.assertEqual(only['interchangeAcknowledgements'][0]['controlNumber'], '000000007')
        mixed = edi.parse(ISA4 + self.TA1 + GROUP4)
        self.assertEqual(len(mixed['transactions']), 1)
        with self.assertRaisesRegex(ValueError, 'TA1 must follow ISA'):
            edi.parse(ISA4 + GROUP4.replace('GE*1*1~', 'GE*1*1~' + self.TA1))
        with self.assertRaisesRegex(ValueError, 'Unclosed or empty'):
            edi.parse(ISA4 + 'IEA*0*000000001~')

    def test_generate_and_read_ta1(self):
        ta1 = edi_ack.generate(X12, {'ackType': 'TA1', 'ackInterchangeControl': '000000009', 'ackTimestamp': NOW,
                                     'ackInterchangeStatus': 'E', 'ackInterchangeNoteCode': '024'})
        self.assertIn('~TA1*000000001*250101*1230*E*024~IEA*0*000000009~', ta1['text'])
        self.assertEqual(edi_ack.read(ta1['text']), {'ackType': 'TA1', 'controlNumber': '000000009', 'groups': [],
                                                     'transactions': [], 'interchanges': [
                {'controlNumber': '000000001', 'status': 'E', 'noteCode': '024', 'date': '250101', 'time': '1230'}]})
        with self.assertRaisesRegex(ValueError, 'cannot itself'):
            edi_ack.generate(ta1['text'], {'ackType': 'TA1', 'ackInterchangeControl': '000000010'})
        with self.assertRaisesRegex(ValueError, 'per-transaction decisions'):
            edi_ack.generate(X12, {'ackType': 'TA1', 'ackInterchangeControl': '000000010',
                                   'ackDecisions': [{'controlNumber': '0001', 'accepted': True}]})

    def test_997_includes_ta1_when_requested(self):
        config = {'ackInterchangeControl': '000000002', 'ackGroupControl': '1', 'ackTimestamp': NOW}
        self.assertNotIn('TA1', edi_ack.generate(X12, config)['text'])
        requested = edi_ack.generate(X12, {**config, 'ackIncludeTA1': 'requested'})['text']
        self.assertIn('~TA1*000000001*250101*1230*A*000~GS*FA', requested)
        self.assertNotIn('TA1', edi_ack.generate(X12.replace('*1*P*>', '*0*P*>'), {**config, 'ackIncludeTA1': 'requested'})['text'])
        result = edi_ack.read(requested)
        self.assertEqual((result['ackType'], result['interchanges'][0]['status']), ('997', 'A'))


class DecodedValueTests(unittest.TestCase):
    def test_parse_decodes_escapes_components_and_repetitions(self):
        parsed = execute('edi_parse', {'ediDecodeValues': True}, EDIFACT)
        self.assertEqual(parsed['segments'][2], {'tag': 'FTX', 'values': ['AAI', '', '', ["A+B'C", 'D']]})
        self.assertEqual(parsed['segments'][0]['values'][1], ['SENDER', '14'])
        x12 = execute('edi_parse', {'ediDecodeValues': 'true'}, X12_5010)
        self.assertEqual(x12['segments'][0]['values'][10], '^', 'ISA keeps its delimiter elements verbatim')
        self.assertEqual(x12['segments'][3]['values'][2], {'repetitions': ['TEST-1', 'TEST-2']})
        self.assertNotIn('values', execute('edi_parse', {}, EDIFACT)['segments'][0])

    def test_decoded_document_renders_back_to_the_same_text(self):
        for text in (EDIFACT, X12_5010):
            with self.subTest(text=text[:3]):
                decoded = edi.decode_values(edi.parse(text))
                self.assertEqual(edi.render(decoded)['text'], text)

    def test_render_escapes_values_and_joins_components(self):
        decoded = edi.decode_values(edi.parse(EDIFACT))
        decoded['segments'][2]['values'][3] = ["50% off: 'today'", 'x+y']
        text = edi.render(decoded)['text']
        self.assertIn("FTX+AAI+++50% off?: ?'today?':x?+y'", text)
        x12 = edi.decode_values(edi.parse(X12))
        x12['segments'][3]['values'][2] = 'A*B'
        with self.assertRaisesRegex(ValueError, 'X12 has no release character'):
            edi.render(x12)
        x12['segments'][3]['values'][2] = ['A', 'B']
        self.assertIn('BEG*00*NE*A>B~', edi.render(x12)['text'])
        x12['segments'][3]['values'][2] = {'repetitions': ['A', 'B']}
        with self.assertRaisesRegex(ValueError, 'repetition separator'):
            edi.render(x12)


class RenderEnvelopeTests(unittest.TestCase):
    def test_recalculate_counts_and_trailer_references(self):
        document = edi.parse(X12)
        segments = document['segments']
        segments.insert(4, {'tag': 'REF', 'elements': ['DP', '100']})
        segments[1]['elements'][5] = '42'  # new GS06
        segments[2]['elements'][1] = '0007'  # new ST02
        with self.assertRaisesRegex(ValueError, 'SE (count|control reference)'):
            edi.render(document)
        text = execute('edi_render', {'ediRecalculateEnvelopes': True}, document)['text']
        self.assertTrue(text.endswith('REF*DP*100~SE*4*0007~GE*1*42~IEA*1*000000001~'))
        edifact = edi.parse(EDIFACT)
        edifact['segments'].insert(2, {'tag': 'BGM', 'elements': ['220', 'PO1']})
        rendered = edi.render(edifact, recalculate=True)['text']
        self.assertTrue(rendered.endswith("UNT+4+1'UNZ+1+REF1'"))

    def test_isa_fixed_widths_are_padded(self):
        document = edi.parse(X12)
        isa = document['segments'][0]['elements']
        isa[5], isa[7], isa[12] = 'ACME', 'BUYER', '42'
        document['segments'][-1]['elements'][1] = '000000042'
        rendered = edi.render(document)
        self.assertEqual((rendered['sender'], rendered['receiver'], rendered['controlNumber']), ('ACME', 'BUYER', '000000042'))
        self.assertIn('*ZZ*ACME           *ZZ*BUYER          *', rendered['text'])


class SplitTests(unittest.TestCase):
    def test_split_mixed_file(self):
        second = X12.replace('000000001', '000000002')
        tricky = EDIFACT.replace('A?+B', "?'UNZ+1+REF1?'")  # an escaped trailer inside data is not a boundary
        content = X12 + '\r\n' + tricky + '\n' + second.replace('~', '~\r\n')
        result = execute('edi_split', {}, content)
        self.assertEqual(result['count'], 3)
        self.assertEqual([(item['format'], item['controlNumber']) for item in result['interchanges']],
                         [('x12', '000000001'), ('edifact', 'REF1'), ('x12', '000000002')])
        self.assertEqual(result['interchanges'][1]['text'], tricky)
        for item in result['interchanges']:
            self.assertEqual(edi.parse(item['text'])['controlNumber'], item['controlNumber'])
        self.assertEqual(result['interchanges'][0]['sender'], 'SENDER')

    def test_split_reports_a_missing_trailer(self):
        with self.assertRaisesRegex(ValueError, 'no IEA trailer'):
            edi.split(X12 + X12[:-len('IEA*1*000000001~')])
        with self.assertRaisesRegex(ValueError, 'no interchange'):
            edi.split('\r\n  \n')


class FunctionalAcknowledgementTests(unittest.TestCase):
    CONFIG = {'ackInterchangeControl': '000000002', 'ackGroupControl': '5', 'ackTimestamp': NOW}
    ERRORS = [{'segment': 'BEG', 'position': 2, 'code': '8',
               'elements': [{'position': 3, 'component': 1, 'reference': '324', 'code': '7', 'value': 'TEST-1'}]}]

    def source(self):
        return ISA4 + GROUP4.replace('GE*1*1', 'GE*2*1').replace('SE*3*0001~', 'SE*3*0001~ST*850*0002~BEG*00*NE*TEST-2~SE*3*0002~')

    def test_997_rejection_details_round_trip(self):
        ack = edi_ack.generate(self.source(), {**self.CONFIG, 'ackDecisions': [
            {'groupControlNumber': '1', 'controlNumber': '0001', 'accepted': False, 'errorCode': '5', 'errors': self.ERRORS},
            {'groupControlNumber': '1', 'controlNumber': '0002', 'accepted': True}]})
        self.assertIn('AK2*850*0001~AK3*BEG*2**8~AK4*3>1*324*7*TEST-1~AK5*R*5~AK2*850*0002~AK5*A~AK9*P*2*2*1~', ack['text'])
        result = edi_ack.read(ack['text'])
        self.assertEqual(result['transactions'][0], {'controlNumber': '0001', 'groupControlNumber': '1', 'status': 'R',
                                                     'errorCode': '5', 'errors': [{'segment': 'BEG', 'position': '2', 'code': '8',
                                                     'elements': [{'position': '3>1', 'code': '7', 'reference': '324', 'value': 'TEST-1'}]}]})
        self.assertEqual(result['groups'][0]['status'], 'P')

    def test_accepted_with_errors_and_default_reject_code(self):
        ack = edi_ack.generate(X12, {**self.CONFIG, 'ackDecisions': [
            {'groupControlNumber': '1', 'controlNumber': '0001', 'accepted': True, 'errors': self.ERRORS}]})
        self.assertIn('AK5*E*5~AK9*E*1*1*1~', ack['text'])
        rejected = edi_ack.generate(X12, {**self.CONFIG, 'ackDecisions': [
            {'groupControlNumber': '1', 'controlNumber': '0001', 'accepted': False}]})
        self.assertIn('AK5*R*5~', rejected['text'], 'AK502 names why the transaction set was rejected')

    def test_999_uses_ik_segments_and_5010_997(self):
        ack = edi_ack.generate(X12_5010, {**self.CONFIG, 'ackType': '999', 'ackDecisions': [
            {'groupControlNumber': '1', 'controlNumber': '0001', 'accepted': False, 'errorCode': 'I5',
             'errors': [{'segment': 'BEG', 'position': 2, 'loop': '', 'code': '8',
                         'elements': [{'position': 3, 'repetition': 2, 'code': '7'}]}]}]})
        self.assertIn('IK3*BEG*2**8~IK4*3::2**7*~IK5*R*I5~', ack['text'])
        self.assertIn('*^*00501*', ack['text'], 'the source repetition separator is reused')
        self.assertEqual(edi_ack.read(ack['text'])['transactions'][0]['errorCode'], 'I5')
        v5010 = edi_ack.generate(X12_5010, {**self.CONFIG, 'ackImplementationVersion': '005010'})
        self.assertIn('*^*00501*', v5010['text'])
        self.assertIn('ST*997*0001~', v5010['text'])
        with self.assertRaisesRegex(ValueError, '0040xx or 0050xx'):
            edi_ack.generate(X12, {**self.CONFIG, 'ackImplementationVersion': '003040'})
        with self.assertRaisesRegex(ValueError, 'delimiter'):
            edi_ack.generate(X12, {**self.CONFIG, 'ackDecisions': [
                {'groupControlNumber': '1', 'controlNumber': '0001', 'accepted': False,
                 'errors': [{'segment': 'BEG', 'position': 2, 'code': '8', 'elements': [{'position': 3, 'code': '7', 'value': 'A*B'}]}]}]})

    def test_contrl_segment_and_element_errors(self):
        ack = edi_ack.generate(EDIFACT, {'ackInterchangeControl': '9', 'ackTimestamp': NOW, 'ackDecisions': [
            {'controlNumber': '1', 'accepted': False, 'errorCode': '13',
             'errors': [{'position': 2, 'code': '13', 'elements': [{'position': 4, 'component': 1, 'code': '12'}]}]}]})
        self.assertIn("UCM+1+ORDERS:D:96A:UN+4+13'UCS+2+13'UCD+12+4:1'UNT+6+1'", ack['text'])
        result = edi_ack.read(ack['text'])
        self.assertEqual(result['transactions'][0]['errors'], [{'position': '2', 'code': '13',
                                                                'elements': [{'position': '4:1', 'code': '12'}]}])
        with self.assertRaisesRegex(ValueError, 'rejected message'):
            edi_ack.generate(EDIFACT, {'ackInterchangeControl': '9', 'ackDecisions': [
                {'controlNumber': '1', 'accepted': True, 'errors': [{'position': 2}]}]})


if __name__ == '__main__':
    unittest.main()
