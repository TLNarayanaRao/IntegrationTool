"""Values and replies that real systems send: database rows, YAML codes, HL7 character sets, mailboxes, queues."""
import ftplib
import gzip
import json
import socket
import tempfile
import threading
import unittest
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from app import avro_activity, copybook, data_quality, event_contracts, integration_stores, email_connectors, hl7, integration_toolkit, mapper, platform_connectors, yaml_documents
from app.data_formats import DataFormats, render_field_text, xml_from_value
from app.excel_activity import _excel_value
from app.faults import MinaFault
from app.file_operations import file_activity
from app.json_exact import dumps_exact, jsonable
from app.record_tools import execute as record_tool
from app.script_transform import execute as transform
from app.transfer import transfer

ROW = {'id': Decimal('7'), 'at': datetime(2026, 1, 2, 3, 4, 5), 'day': date(2026, 1, 2), 'tm': time(3, 4),
       'amt': Decimal('1E+2'), 'raw': b'\x00\xff', 'key': uuid.UUID(int=1)}
AS_JSON = {'id': 7, 'at': '2026-01-02T03:04:05', 'day': '2026-01-02', 'tm': '03:04:00', 'amt': 100,
           'raw': 'AP8=', 'key': '00000000-0000-0000-0000-000000000001'}


class DatabaseRowTests(unittest.TestCase):
    def test_a_database_row_is_json(self):
        self.assertEqual(json.loads(dumps_exact([ROW])), [AS_JSON])
        self.assertEqual(json.loads(dumps_exact([ROW], default=str)), [AS_JSON])

    def test_jsonable_keeps_numbers_exact_and_copies_only_what_changes(self):
        plain = {'a': [1, Decimal('1.10'), None], 'b': 'x'}
        self.assertIs(jsonable(plain), plain)
        changed = jsonable({'keep': plain, 'rows': [ROW]})
        self.assertIs(changed['keep'], plain)
        self.assertEqual(changed['rows'][0]['at'], '2026-01-02T03:04:05')
        self.assertIsInstance(changed['rows'][0]['id'], Decimal)
        self.assertIsInstance(ROW['at'], datetime)

    def test_xml_uses_xml_schema_spelling(self):
        element = xml_from_value('row', ROW)
        self.assertEqual({child.tag: child.text for child in element},
                         {'id': '7', 'at': '2026-01-02T03:04:05', 'day': '2026-01-02', 'tm': '03:04:00', 'amt': '100',
                          'raw': 'AP8=', 'key': AS_JSON['key']})
        self.assertEqual(xml_from_value('v', 1e-05).text, '0.00001')

    def test_flat_file_fields_have_no_exponent_and_no_python_bytes(self):
        self.assertEqual([render_field_text(value) for value in (Decimal('1E+2'), 1e-05, 1.5, b'\x00\xff')],
                         ['100', '0.00001', '1.5', 'AP8='])

    def test_mapper_and_template_text(self):
        self.assertEqual([mapper._text(ROW[name]) for name in ('at', 'day', 'tm', 'amt', 'raw')],
                         ['2026-01-02T03:04:05', '2026-01-02', '03:04:00', '100', 'AP8='])
        result = integration_toolkit.execute('render_template', {
            'template': '{{at}}|{{amt}}|{{raw}}', 'outputFormat': 'text', 'data': ROW}, ROW)
        self.assertEqual(result['text'], '2026-01-02T03:04:05|100|AP8=')

    def test_dates_are_validated_and_compared_as_text(self):
        schema = {'type': 'object', 'properties': {'day': {'type': 'string', 'format': 'date'}, 'at': {'type': 'string'}}}
        self.assertTrue(data_quality.validate_document(
            {'schemaText': json.dumps(schema), 'documentType': 'json'}, ROW)['valid'])

    def test_script_transform_output(self):
        script = '%dw 2.0\noutput {}\n---\n'
        csv = transform(script.format('text/csv') + '[{at: payload.at, amt: payload.amt, ok: true, list: [1,2]}]', payload=ROW)
        self.assertEqual(csv, 'at,amt,ok,list\n2026-01-02T03:04:05,100,true,"[1,2]"\n')
        xml = transform(script.format('application/xml') + '{r: {day: payload.day, raw: payload.raw}}', payload=ROW)
        self.assertEqual(xml, '<r><day>2026-01-02</day><raw>AP8=</raw></r>')

    def test_excel_cells_hold_text_not_python_values(self):
        self.assertEqual(_excel_value(b'\x00\xff', False), ('AP8=', None, True))
        self.assertEqual(_excel_value({'at': ROW['at'], 'n': Decimal('1.10')}, False)[0], '{"at":"2026-01-02T03:04:05","n":1.10}')

    def test_cloudevent_attributes(self):
        event = event_contracts.execute('cloudevent_encode', {'eventAttributes': {
            'source': '/orders', 'type': 'created', 'time': datetime(2026, 1, 2, tzinfo=timezone.utc)}}, ROW)
        self.assertEqual(event['time'], '2026-01-02T00:00:00+00:00')

    def test_a_database_row_matches_the_same_row_from_a_file(self):
        joined = record_tool('join_records', {'recordKey': 'day', 'records': [ROW], 'referenceRows': [{'day': '2026-01-02', 'x': 1}]})
        self.assertEqual(joined['matchedCount'], 1)
        compared = record_tool('compare_records', {'recordKey': 'id', 'previousRows': [AS_JSON], 'currentRows': [ROW]})
        self.assertEqual((compared['unchangedCount'], compared['updated']), (1, []))
        changed = record_tool('compare_records', {'recordKey': 'id', 'previousRows': [{**AS_JSON, 'day': '2026-01-03'}], 'currentRows': [ROW]})
        self.assertEqual(len(changed['updated']), 1)

    def test_find_changes_compares_a_date_with_its_saved_text(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, \
                mock.patch.dict('os.environ', {'MINA_INTEGRATION_STORES_FILE': str(Path(folder)/'stores.db')}):
            cfg = {'changeProfile': uuid.uuid4().hex, 'recordKey': 'id', 'compareFields': 'day', 'confirmMode': 'immediate'}
            integration_stores.find_changes('scope', {**cfg, 'records': [ROW]})
            result = integration_stores.find_changes('scope', {**cfg, 'records': [{**ROW, 'amt': Decimal('5')}]})
            self.assertEqual((result['updatedCount'], result['unchangedCount']), (0, 1))


class FileTests(unittest.TestCase):
    def test_a_cut_off_gzip_file_is_a_file_fault(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'a.gz'
            path.write_bytes(gzip.compress(b'hello' * 50)[:-9])
            with self.assertRaises(OSError) as caught:
                file_activity('read', {'path': str(path), 'compression': 'gzip'}, None)
            self.assertIn('a.gz is not a complete gzip file', str(caught.exception))

    def test_a_missing_mapped_text_writes_an_empty_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'a.txt'
            file_activity('write', {'path': str(path), 'textContent': None}, {'other': 1})
            self.assertEqual(path.read_bytes(), b'')


class FlatFileTests(unittest.TestCase):
    def flat(self, **cfg):
        return DataFormats().flat_data(cfg, {'last': None})

    def test_a_typed_tab_is_a_tab(self):
        for delimiter in ('\\t', 'Tab', '\t'):
            with self.subTest(delimiter):
                parsed = self.flat(operation='parse', delimiter=delimiter, header=True, text='id\tname\n1\tAnn\n')
                self.assertEqual(parsed['records'], [{'id': '1', 'name': 'Ann'}])
                rendered = self.flat(operation='render', delimiter=delimiter, header=True, fields='id,name', records=parsed['records'])
                self.assertEqual(rendered['text'], 'id\tname\n1\tAnn\n')

    def test_a_number_is_never_cut_to_fit_a_fixed_field(self):
        layout = {'operation': 'render', 'format': 'fixed', 'fields': 'id,name', 'widths': '4,3'}
        self.assertEqual(self.flat(**layout, records=[{'id': 12, 'name': 'Anna'}])['text'][:7], '12  Ann')
        for cfg, value in (({}, 12345), ({'fieldTypes': 'integer,string'}, '12345')):
            with self.subTest(value=value), self.assertRaises(Exception) as caught:
                self.flat(**layout, **cfg, records=[{'id': value, 'name': 'A'}])
            self.assertIn('exceeds fixed field width: id', str(caught.exception))


class AvroTests(unittest.TestCase):
    DECIMAL = {'type': 'bytes', 'logicalType': 'decimal', 'precision': 10, 'scale': 2}
    TIMESTAMP = {'type': 'long', 'logicalType': 'timestamp-millis'}

    def round_trip(self, kind, value):
        schema = {'type': 'record', 'name': 'R', 'fields': [{'name': 'f', 'type': kind}]}
        data = avro_activity.run_avro('render', {'avroSchema': schema, 'value': {'f': value}}, {'last': None})['avroBytes']
        return avro_activity.run_avro('parse', {'avroBytes': data}, {'last': None})['value'][0]['f']

    def test_json_and_database_values_fit_their_fields(self):
        for kind, value, expected in (
                (self.DECIMAL, 12.5, '12.50'), (['null', self.DECIMAL], 12, '12.00'), (['null', 'double'], Decimal('1.5'), 1.5),
                (['null', 'long'], Decimal('7'), 7), (['null', 'string', 'long'], Decimal('7'), 7), ('string', date(2026, 1, 2), '2026-01-02'),
                (['null', 'string', 'long'], date(2026, 1, 2), '2026-01-02'),
                ({'type': 'int', 'logicalType': 'date'}, '2026-01-02T00:00:00', '2026-01-02')):
            with self.subTest(kind=kind, value=value):
                self.assertEqual(self.round_trip(kind, value), expected)

    def test_a_time_without_zone_is_utc_on_every_operating_system(self):
        for value in ('2026-01-02T03:04:05', datetime(2026, 1, 2, 3, 4, 5)):
            written = avro_activity._writer_value(self.TIMESTAMP, value, {})
            self.assertEqual(written, datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
            self.assertEqual(self.round_trip(self.TIMESTAMP, value), '2026-01-02T03:04:05+00:00')


class FtpListTests(unittest.TestCase):
    def list(self, remote, folders=('/in',)):
        client = mock.Mock()
        client.retrlines.side_effect = ftplib.error_perm('550 No files found')
        client.pwd.return_value = '/'

        def cwd(path):
            if path != '/' and path not in folders:
                raise ftplib.error_perm('550 No such directory')
        client.cwd.side_effect = cwd
        with mock.patch.object(ftplib, 'FTP', return_value=client):
            return transfer('ftp', 'dir', {'host': 'ftp.test', 'remotePath': remote})

    def test_an_empty_folder_is_an_empty_list(self):
        for remote in ('/in', '/in/*.csv', ''):
            with self.subTest(remote):
                self.assertEqual(self.list(remote), {'directory': '/', 'entries': []})

    def test_a_missing_folder_is_still_a_fault(self):
        for remote in ('/typo', '/typo/*.csv'):
            with self.subTest(remote), self.assertRaises(ftplib.error_perm):
                self.list(remote)


class CopybookTests(unittest.TestCase):
    BOOK = '01 R.\n 05 NAME PIC X(6).\n 05 A PIC S9(31)V99 COMP-3.\n'

    def test_long_packed_numbers_keep_every_digit(self):
        amount = '-1234567890123456789012345678901.12'
        data = copybook.execute('copybook_render', {'copybook': self.BOOK}, [{'NAME': 'x', 'A': amount}])['payload']
        self.assertEqual(copybook.execute('copybook_parse', {'copybook': self.BOOK}, data)['records'], [{'NAME': 'x', 'A': amount}])

    def test_unsupported_values_raise_the_documented_fault(self):
        for record in ({'NAME': 'Łuk'}, {'A': 'NaN'}, {'A': '1e999999'}):
            with self.subTest(record), self.assertRaises(copybook.CopybookFault) as caught:
                copybook.execute('copybook_render', {'copybook': self.BOOK}, [record])
            self.assertEqual(caught.exception.fault_type, 'COPYBOOK_RENDER')


class YamlScalarTests(unittest.TestCase):
    CODES = {'country': 'NO', 'flag': 'yes', 'zip': '01234', 'opens': '12:30', 'word': 'true', 'exp': '1e3', 'oct': '0o17',
             'none': 'null', 'under': '1_000', 'dot': '.5', 'hex': '0x1F', 'day': '2026-01-02'}

    def parse(self, text):
        return yaml_documents.execute('yaml_parse', {}, text)['data']

    def test_codes_stay_text(self):
        self.assertEqual(self.parse('country: NO\nzip: 01234\nopens: 12:30\nflag: yes\nn: 1_000'),
                         {'country': 'NO', 'zip': '01234', 'opens': '12:30', 'flag': 'yes', 'n': '1_000'})

    def test_numbers_and_booleans_are_typed(self):
        self.assertEqual(self.parse('a: true\nb: False\nc: -2\nd: 1e3\ne: .5\nf: 0x1F\ng: 0o17\nh: 0\ni: ~'),
                         {'a': True, 'b': False, 'c': -2, 'd': 1000, 'e': .5, 'f': 31, 'g': 15, 'h': 0, 'i': None})

    def test_the_python_loader_reads_the_same(self):
        import yaml
        text = 'a: NO\nb: 01234\nc: 12:30\nd: 7\ne: true'
        self.assertEqual(yaml.load(text, yaml_documents._PlainLoader), self.parse(text))

    def test_rendered_text_is_read_back_as_text_by_both_yaml_versions(self):
        import yaml
        text = yaml_documents.execute('yaml_render', {}, self.CODES)['text']
        self.assertEqual(self.parse(text), self.CODES)
        self.assertEqual(yaml.safe_load(text), self.CODES)

    def test_a_database_row_renders(self):
        data = self.parse(yaml_documents.execute('yaml_render', {}, {name: ROW[name] for name in ('id', 'tm', 'amt', 'key')})['text'])
        self.assertEqual(data, {'id': 7, 'tm': '03:04:00', 'amt': 100, 'key': AS_JSON['key']})


def adt(charset=''):
    return f'MSH|^~\\&|A|B|C|D|20260101||ADT^A01|M1|P|2.5||||||{charset}\rPID|1||7||Müller\r'


class Hl7CharacterSetTests(unittest.TestCase):
    def send(self, message, reply):
        listener, received = socket.socket(), []
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(5)

        def serve():
            connection, _ = listener.accept()
            with connection:
                data = b''
                while not data.endswith(b'\x1c\r'):
                    data += connection.recv(65536)
                received.append(data)
                connection.sendall(b'\x0b' + reply + b'\x1c\r')
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            return hl7.execute('mllp_send', {'host': '127.0.0.1', 'port': listener.getsockname()[1], 'timeoutSeconds': 5}, message), received
        finally:
            thread.join(5)
            listener.close()

    ACK = b'MSH|^~\\&|C|D|A|B|20260101||ACK|X1|P|2.5\rMSA|AA|M1\r'

    def test_the_declared_character_set_is_sent(self):
        for charset, expected in (('8859/1', b'M\xfcller'), ('UNICODE UTF-8', 'Müller'.encode()), ('', 'Müller'.encode())):
            with self.subTest(charset):
                self.assertIn(expected, self.send(adt(charset), self.ACK)[1][0])

    def test_a_character_outside_the_set_is_refused_before_sending(self):
        with self.assertRaises(MinaFault if issubclass(hl7.HL7Fault, MinaFault) else hl7.HL7Fault) as caught:
            hl7._frame(adt('8859/1').replace('Müller', 'Łukasz'))
        self.assertEqual(caught.exception.fault_type, 'MLLP_PROTOCOL')

    def test_bytes_are_read_by_the_declared_set(self):
        raw = adt('8859/2').replace('Müller', 'Łukasz').encode('iso8859-2')
        self.assertIn('Łukasz', json.dumps(hl7.execute('hl7_parse', {}, raw), ensure_ascii=False))

    def test_only_an_acknowledgement_of_this_message_is_success(self):
        for reply in (self.ACK.split(b'MSA')[0], self.ACK.replace(b'AA|M1', b'AA|OTHER')):
            with self.subTest(reply=reply), self.assertRaises(hl7.HL7Fault) as caught:
                self.send(adt(), reply)
            self.assertEqual(caught.exception.fault_type, 'MLLP_PROTOCOL')


class Mailbox:
    """The few imaplib calls Receive Email makes."""
    capabilities = ('UIDPLUS',)

    def __init__(self, messages, broken_store=()):
        self.messages, self.broken_store, self.seen = messages, broken_store, []

    def login(self, *args): return 'OK', [b'']
    def select(self, *args, **kwargs): return 'OK', [b'']
    def logout(self): return 'BYE', [b'']

    def uid(self, command, *args):
        if command == 'SEARCH':
            return 'OK', [' '.join(uid for uid in self.messages if uid not in self.seen).encode()]
        raw = self.messages[args[0]]
        if command == 'STORE':
            if args[0] in self.broken_store:
                raise OSError('connection reset')
            self.seen.append(args[0])
            return 'OK', [b'']
        if 'SIZE' in args[1]:
            return 'OK', [f'1 (RFC822.SIZE {len(raw)})'.encode()]
        return 'OK', [(b'1 (BODY[]', raw), b')']


class ReceiveEmailTests(unittest.TestCase):
    GOOD = b'From: a@example.com\r\nSubject: %s\r\n\r\nHi\r\n'

    def receive(self, box, **cfg):
        with mock.patch.object(email_connectors.imaplib, 'IMAP4_SSL', lambda *a, **k: box):
            return email_connectors.execute('email_receive', cfg, None, 'imap', {'host': 'mail.test', 'username': 'u', 'password': 'p'})

    def test_one_unreadable_message_does_not_lose_the_others(self):
        box = Mailbox({'1': self.GOOD % b'one', '2': b'\r\nnot a message', '3': self.GOOD % b'three'})
        result = self.receive(box)
        self.assertEqual([item['subject'] for item in result['messages']], ['one', 'three'])
        self.assertEqual([item['uid'] for item in result['skipped']], ['2'])
        self.assertEqual(box.seen, ['1', '3'])

    def test_oversized_messages_do_not_block_the_mailbox(self):
        box = Mailbox({'1': self.GOOD % b'big' + b'x' * 5000, '2': self.GOOD % b'two', '3': self.GOOD % b'three'})
        result = self.receive(box, maxMessages=1, maxMessageBytes=2000)
        self.assertEqual([item['uid'] for item in result['messages']], ['2'])
        self.assertEqual(result['count'], 1)

    def test_a_lost_connection_returns_what_was_already_marked(self):
        box = Mailbox({uid: self.GOOD % uid.encode() for uid in '123'}, broken_store='2')
        self.assertEqual([item['uid'] for item in self.receive(box)['messages']], ['1'])
        with self.assertRaises(Exception) as caught:
            self.receive(box)  # nothing was marked this time: report the failure
        self.assertEqual(caught.exception.fault_type, 'EMAIL_RECEIVE')


class CloudQueueTests(unittest.TestCase):
    def run_sqs(self, operation, body, attributes=None):
        client = mock.Mock()
        client.receive_message.return_value = {'Messages': [{'MessageId': '1', 'ReceiptHandle': 'r', 'Body': body,
                                                             **({'Attributes': attributes} if attributes else {})}]}
        with mock.patch.object(platform_connectors, '_aws', return_value=client):
            return platform_connectors.execute(operation, {'queueUrl': 'q'}, None)

    def test_redeliveries_are_counted(self):
        self.assertEqual(self.run_sqs('sqs_receive', 'x', {'ApproximateReceiveCount': '3'})['receiveCount'], 3)
        self.assertEqual(self.run_sqs('sqs_receive', 'x')['receiveCount'], 1)

    def test_bucket_events_through_sns(self):
        event = {'Records': [{'eventSource': 'aws:s3', 'eventName': 'ObjectCreated:Put',
                              's3': {'bucket': {'name': 'b'}, 'object': {'key': 'a+b.csv'}}}]}
        for body in (event, {'Type': 'Notification', 'Message': json.dumps(event)}):
            with self.subTest(body=body):
                self.assertEqual(self.run_sqs('s3_event', json.dumps(body))['records'][0]['key'], 'a b.csv')


if __name__ == '__main__':
    unittest.main()
