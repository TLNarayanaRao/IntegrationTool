import socket
import threading
import time
import unittest

from app import hl7
from app.hl7 import HL7Fault, execute

ADT = '\r'.join([
    'MSH|^~\\&|SENDAPP|SENDFAC|RECVAPP|RECVFAC|20240102030405||ADT^A01^ADT_A01|MSG00001|P|2.5.1',
    'EVN|A01|20240102030405',
    'PID|1||12345^^^HOSP^MR~67890^^^SSA^SS||Doe^John^Q||19800101|M|||1 Main St^^Town^ST^12345',
    'NK1|1|Roe&Jr^Jane|SPO',
    'OBX|1|TX|NOTE||Line one\\.br\\Line two \\T\\ more \\F\\ pipe \\S\\ caret \\R\\ tilde \\E\\ back \\X41\\',
    'PID|2||99999',
]) + '\r'


def _ack(control_id, code='AA', text=''):
    msa = f'MSA|{code}|{control_id}' + (f'|{text}' if text else '')
    return f'MSH|^~\\&|RECVAPP|RECVFAC|SENDAPP|SENDFAC|20240102||ACK^A01^ACK|A1|P|2.5.1\r{msa}\r'


class _Server:
    """One-shot MLLP server on 127.0.0.1 with a configurable responder."""

    def __init__(self, respond):
        self.respond, self.received = respond, b''
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        conn, _ = self.sock.accept()
        with conn:
            conn.settimeout(5)
            data = b''
            while not data.endswith(b'\x1c\r'):
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            self.received = data
            reply = self.respond(data)
            if reply is None:
                time.sleep(1.0)
                return
            conn.sendall(reply)

    def close(self):
        self.thread.join(3)
        self.sock.close()


def _framed(text):
    return b'\x0b' + text.encode() + b'\x1c\r'


class ParseTests(unittest.TestCase):
    def test_adt_structure(self):
        result = execute('hl7_parse', {'hl7Message': ADT}, None)
        self.assertEqual((result['messageType'], result['triggerEvent'], result['messageStructure']),
                         ('ADT', 'A01', 'ADT_A01'))
        self.assertEqual(result['controlId'], 'MSG00001')
        self.assertEqual(result['version'], '2.5.1')
        self.assertEqual(result['processingId'], 'P')
        self.assertEqual(result['sendingApplication'], 'SENDAPP')
        self.assertEqual(result['receivingFacility'], 'RECVFAC')
        self.assertEqual(result['timestamp'], '20240102030405')
        self.assertEqual(result['segmentCount'], 6)
        self.assertEqual(result['separators'], {'field': '|', 'component': '^', 'repetition': '~',
                                                'escape': '\\', 'subcomponent': '&'})
        msh = result['segments'][0]
        self.assertEqual(msh['fields'][0], '|')
        self.assertEqual(msh['fields'][1], '^~\\&')
        self.assertEqual(msh['fields'][8], ['ADT', 'A01', 'ADT_A01'])
        pid = result['segments'][2]['fields']
        self.assertEqual(pid[2], {'repetitions': [['12345', '', '', 'HOSP', 'MR'], ['67890', '', '', 'SSA', 'SS']]})
        self.assertEqual(pid[4], ['Doe', 'John', 'Q'])
        self.assertEqual(pid[6], '19800101')
        nk1 = result['segments'][3]['fields']
        self.assertEqual(nk1[1], [['Roe', 'Jr'], 'Jane'])
        obx = result['segments'][4]['fields']
        self.assertEqual(obx[4], 'Line one\nLine two & more | pipe ^ caret ~ tilde \\ back A')
        values = result['values']
        self.assertEqual(values['PID-5.1'], 'Doe')
        self.assertEqual(values['PID-5.2'], 'John')
        self.assertEqual(values['PID-3'], '12345')
        self.assertEqual(values['PID-3.4'], 'HOSP')
        self.assertEqual(values['PID-1'], '1')  # first occurrence wins
        self.assertEqual(values['NK1-2.1.2'], 'Jr')
        self.assertEqual(values['MSH-9.2'], 'A01')

    def test_raw_mode(self):
        result = execute('hl7_parse', {'hl7Message': ADT, 'hl7DecodeValues': 'false'}, None)
        self.assertEqual(result['segments'][2]['fields'][4], 'Doe^John^Q')
        self.assertEqual(result['values']['PID-5.1'], 'Doe')

    def test_terminators_and_framing(self):
        expected = execute('hl7_parse', {'hl7Message': ADT}, None)['segments']
        for text in (ADT.replace('\r', '\r\n'), ADT.replace('\r', '\n'), '\x0b' + ADT + '\x1c\r'):
            self.assertEqual(execute('hl7_parse', {}, text)['segments'], expected)
        framed = b'\xef\xbb\xbf' + _framed(ADT)
        self.assertEqual(execute('hl7_parse', {'hl7Message': ''}, framed)['segments'], expected)
        self.assertEqual(execute('hl7_parse', {}, {'message': ADT})['controlId'], 'MSG00001')

    def test_custom_separators_and_truncation(self):
        text = 'MSH#*!/$#A#B#C#D#20240101##ORU*R01#X1#P#2.7\rOBX#1#ST#a*b!c$d#x/F/y'
        result = execute('hl7_parse', {'hl7Message': text}, None)
        self.assertEqual(result['separators'], {'field': '#', 'component': '*', 'repetition': '!',
                                                'escape': '/', 'subcomponent': '$'})
        self.assertEqual(result['messageType'], 'ORU')
        obx = result['segments'][1]['fields']
        self.assertEqual(obx[2], {'repetitions': [['a', 'b'], ['c', 'd']]})
        self.assertEqual(obx[3], 'x#y')

    def test_truncation_character_reported(self):
        text = 'MSH|^~\\&#|A|B|C|D|20240101||ORU^R01|X1|P|2.7\rOBX|1|ST|v'
        result = execute('hl7_parse', {'hl7Message': text}, None)
        self.assertEqual(result['separators']['truncation'], '#')
        self.assertEqual(result['segments'][0]['fields'][1], '^~\\&#')
        self.assertEqual(execute('hl7_render', {'hl7Segments': result['segments'],
                                                'hl7Separators': result['separators']}, None)['message'], text + '\r')

    def test_parse_errors(self):
        cases = ['', '   ', 'PID|1|x', 'MSH|^~|A', 'MSH|^^\\&|A|B', 'MSH|^~\\&|A\rpid|1', 'MSH|^~\\&|A\rPID-1']
        for text in cases:
            with self.subTest(text=text), self.assertRaises(HL7Fault) as caught:
                execute('hl7_parse', {'hl7Message': text}, None)
            self.assertEqual(caught.exception.fault_type, 'HL7_PARSE')
        with self.assertRaises(HL7Fault) as caught:
            execute('hl7_parse', {'hl7Message': 'MSH|^~\\&|A\rEVN|1\rbad|x'}, None)
        self.assertIn('Segment 3', str(caught.exception))

    def test_size_limit(self):
        original = hl7.MAX_BYTES
        hl7.MAX_BYTES = 100
        try:
            with self.assertRaises(HL7Fault) as caught:
                execute('hl7_parse', {'hl7Message': ADT}, None)
            self.assertEqual(caught.exception.fault_type, 'HL7_PARSE')
        finally:
            hl7.MAX_BYTES = original


class RenderTests(unittest.TestCase):
    def test_round_trip_decoded(self):
        parsed = execute('hl7_parse', {'hl7Message': ADT}, None)
        result = execute('hl7_render', {'hl7Segments': parsed['segments']}, None)
        canonical = ADT.replace('\\X41\\', 'A')  # hex escapes decode to plain text
        self.assertEqual(result['message'], canonical)
        self.assertEqual((result['segmentCount'], result['controlId'], result['messageType']), (6, 'MSG00001', 'ADT'))

    def test_round_trip_raw_and_payload(self):
        parsed = execute('hl7_parse', {'hl7Message': ADT, 'hl7DecodeValues': False}, None)
        result = execute('hl7_render', {'hl7EscapeValues': 'false', 'hl7Terminator': '\r\n'}, parsed)
        self.assertEqual(result['message'], ADT.replace('\r', '\r\n'))

    def test_escapes_and_separators(self):
        segments = [{'id': 'MSH', 'fields': ['|', '^~\\&', 'A', '', '', '', '', '', ['ORU', 'R01'], 'C1']},
                    {'id': 'OBX', 'fields': ['1', 'a|b^c~d&e\\f\ng', {'repetitions': [['x', ['y', 'z']], 'w']}, None, 7]}]
        message = execute('hl7_render', {'hl7Segments': segments}, None)['message']
        self.assertEqual(message.split('\r')[1], 'OBX|1|a\\F\\b\\S\\c\\R\\d\\T\\e\\E\\f\\.br\\g|x^y&z~w||7')
        reparsed = execute('hl7_parse', {'hl7Message': message}, None)
        self.assertEqual(reparsed['segments'][1]['fields'][1], 'a|b^c~d&e\\f\ng')
        alt = execute('hl7_render', {'hl7Segments': segments, 'hl7Separators': {
            'field': '#', 'component': '*', 'repetition': '!', 'escape': '/', 'subcomponent': '$'}}, None)
        self.assertTrue(alt['message'].startswith('MSH#*!/$#A#'))

    def test_render_errors(self):
        for segments in (None, [], [{'id': 'msh', 'fields': []}], [{'id': 'MSH', 'fields': ['|', '^~\\&', {'bad': 1}]}],
                         [{'id': 'PID', 'fields': []}], ['MSH'], [{'id': 'MSH', 'fields': 'x'}]):
            with self.subTest(segments=segments), self.assertRaises(HL7Fault) as caught:
                execute('hl7_render', {'hl7Segments': segments}, None)
            self.assertEqual(caught.exception.fault_type, 'HL7_RENDER')
        with self.assertRaises(HL7Fault):
            execute('hl7_render', {'hl7Segments': [{'id': 'MSH', 'fields': []}], 'hl7Terminator': ';'}, None)


class AckTests(unittest.TestCase):
    def test_accept(self):
        result = execute('hl7_ack', {'ackControlId': 'ACK1'}, ADT)
        self.assertEqual((result['ackCode'], result['controlId'], result['acknowledgedControlId']), ('AA', 'ACK1', 'MSG00001'))
        parsed = execute('hl7_parse', {'hl7Message': result['message']}, None)
        self.assertEqual(parsed['sendingApplication'], 'RECVAPP')
        self.assertEqual(parsed['sendingFacility'], 'RECVFAC')
        self.assertEqual(parsed['receivingApplication'], 'SENDAPP')
        self.assertEqual(parsed['receivingFacility'], 'SENDFAC')
        self.assertEqual((parsed['messageType'], parsed['triggerEvent'], parsed['messageStructure']), ('ACK', 'A01', 'ACK'))
        self.assertEqual((parsed['controlId'], parsed['processingId'], parsed['version']), ('ACK1', 'P', '2.5.1'))
        self.assertEqual([s['id'] for s in parsed['segments']], ['MSH', 'MSA'])
        self.assertEqual(parsed['values']['MSA-2'], 'MSG00001')

    def test_error_with_err(self):
        result = execute('hl7_ack', {'hl7Message': ADT, 'ackCode': 'ae', 'ackText': 'Bad | PID',
                                     'errorCode': '101', 'errorSegment': 'PID', 'errorField': '5', 'ackVersion': '2.6'}, None)
        parsed = execute('hl7_parse', {'hl7Message': result['message']}, None)
        values = parsed['values']
        self.assertEqual(result['ackCode'], 'AE')
        self.assertTrue(result['controlId'].startswith('ACK') and len(result['controlId']) <= 20)
        self.assertEqual(parsed['version'], '2.6')
        self.assertEqual((values['MSA-1'], values['MSA-2'], values['MSA-3']), ('AE', 'MSG00001', 'Bad | PID'))
        self.assertEqual((values['ERR-2.1'], values['ERR-2.3']), ('PID', '5'))
        self.assertEqual((values['ERR-3.1'], values['ERR-3.3'], values['ERR-4']), ('101', 'HL70357', 'E'))
        default = execute('hl7_parse', {}, execute('hl7_ack', {'ackCode': 'CR'}, ADT)['message'])
        self.assertEqual(default['values']['ERR-3.1'], '207')

    def test_ack_errors(self):
        for cfg in ({'ackCode': 'XX'}, {'ackCode': 'AE', 'errorCode': 'abc'}, {'ackCode': 'AR', 'errorSegment': 'toolong'}):
            with self.subTest(cfg=cfg), self.assertRaises(HL7Fault) as caught:
                execute('hl7_ack', cfg, ADT)
            self.assertEqual(caught.exception.fault_type, 'HL7_ACK')


class MllpTests(unittest.TestCase):
    def _send(self, respond, **cfg):
        server = _Server(respond)
        try:
            return server, execute('mllp_send', {'host': '127.0.0.1', 'port': str(server.port), **cfg}, ADT)
        finally:
            server.close()

    def test_send_with_ack(self):
        server, result = self._send(lambda data: _framed(_ack('MSG00001')))
        self.assertTrue(server.received.startswith(b'\x0bMSH|'))
        self.assertTrue(server.received.endswith(b'\r\x1c\r'))
        self.assertEqual(result['bytesSent'], len(server.received))
        self.assertEqual((result['ackCode'], result['acknowledgedControlId']), ('AA', 'MSG00001'))
        self.assertIn('MSA|AA|MSG00001', result['ack'])

    def test_send_without_waiting(self):
        _, result = self._send(lambda data: b'', waitForAck='false')
        self.assertIsNone(result['ack'])
        self.assertIsNone(result['ackCode'])

    def test_nack(self):
        with self.assertRaises(HL7Fault) as caught:
            self._send(lambda data: _framed(_ack('MSG00001', 'AE', 'Unknown patient')))
        self.assertEqual(caught.exception.fault_type, 'HL7_NACK')
        self.assertEqual(caught.exception.details['ackCode'], 'AE')
        self.assertEqual(caught.exception.details['text'], 'Unknown patient')

    def test_timeout(self):
        started = time.monotonic()
        with self.assertRaises(HL7Fault) as caught:
            self._send(lambda data: None, timeoutSeconds='0.3')
        self.assertEqual(caught.exception.fault_type, 'MLLP_TIMEOUT')
        self.assertLess(time.monotonic() - started, 3)

    def test_protocol_error(self):
        with self.assertRaises(HL7Fault) as caught:
            self._send(lambda data: _ack('MSG00001').encode())
        self.assertEqual(caught.exception.fault_type, 'MLLP_PROTOCOL')

    def test_connection_refused(self):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        with self.assertRaises(HL7Fault) as caught:
            execute('mllp_send', {'host': '127.0.0.1', 'port': port, 'timeoutSeconds': 2}, ADT)
        self.assertIn(caught.exception.fault_type, ('MLLP_CONNECTION', 'MLLP_TIMEOUT'))


if __name__ == '__main__':
    unittest.main()
