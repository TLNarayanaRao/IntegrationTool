"""Regression tests from the B2B, event-contract and cloud-platform activity audit."""
import asyncio
import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app import event_contracts, platform_connectors, trading_partner
from app.models import Activity, ProcessDefinition, Transition
from app.runtime import WorkflowRuntime
from tests.test_trading_partner import X12, identity

DOCUMENTATION = Path(__file__).resolve().parents[2] / 'frontend' / 'public' / 'help' / 'documentation-data.json'


def _caught(config, error_type, payload=None):
    """Run one basic activity followed by a typed (not catch-all) Catch handler."""
    process = ProcessDefinition(activities=[
        Activity(id='start', type='start', name='Start'),
        Activity(id='op', type='basic', name='Operation', config=config),
        Activity(id='catch', type='catch', name='Typed Catch', config={'catchAll': False, 'errorType': error_type}),
        Activity(id='end', type='end', name='End'),
    ], transitions=[Transition(id='one', source='start', target='op'),
                    Transition(id='handled', source='catch', target='end')])
    return asyncio.run(WorkflowRuntime().run(process, payload if payload is not None else {}))


def _event(**extra):
    return {'specversion': '1.0', 'id': 'a', 'source': '/orders', 'type': 'order.created', **extra}


class CloudFaultTypeTests(unittest.TestCase):
    def test_cloud_activity_failures_use_the_declared_activity_error_type(self):
        result = _caught({'operation': 's3_list'}, 'ActivityError')
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual((result.output['type'], result.output['message']), ('ActivityError', 'bucket is required'))

    def test_provider_errors_keep_aws_metadata_for_retry_matching(self):
        from app.retry_policy import matches_fault

        class ClientError(Exception):
            response = {'Error': {'Code': 'ThrottlingException'}}

        sdk = MagicMock()
        sdk.send_message.side_effect = ClientError('throttled')
        with patch.object(platform_connectors, '_aws', return_value=sdk), self.assertRaises(ClientError) as raised:
            platform_connectors.execute('sqs_send', {'queueUrl': 'queue'}, {'id': 1})
        self.assertEqual(raised.exception.fault_type, 'ActivityError')
        self.assertTrue(matches_fault({'ThrottlingException'}, raised.exception))
        self.assertEqual(WorkflowRuntime.fault_payload(raised.exception, 'op')['type'], 'ActivityError')

    def test_cdc_ack_reports_missing_or_invalid_change_id_before_connecting(self):
        with patch.dict(os.environ, {'MINA_POSTGRES_CDC_DSN': 'postgresql://unused.invalid/db'}):
            for config, message in (({'channel': 'c', 'leaseToken': 't'}, 'changeId is required'),
                                    ({'channel': 'c', 'leaseToken': 't', 'changeId': 'abc'}, 'changeId must be an integer')):
                with self.subTest(config=config), self.assertRaisesRegex(ValueError, message) as raised:
                    platform_connectors.execute('cdc_ack', config, None)
                self.assertEqual(raised.exception.fault_type, 'ActivityError')

    def test_invalid_number_settings_report_the_field(self):
        with patch.object(platform_connectors, '_aws', return_value=MagicMock()), \
                self.assertRaisesRegex(ValueError, '^limit must be an integer$'):
            platform_connectors.execute('s3_list', {'bucket': 'b', 'limit': 'ten'}, None)


class EventContractAuditTests(unittest.TestCase):
    def test_event_contract_failures_use_the_declared_validation_type(self):
        result = _caught({'operation': 'cloudevent_decode'}, 'VALIDATION', {'id': 'not-an-event'})
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['type'], 'VALIDATION')
        with self.assertRaises(ValueError) as raised:
            event_contracts.execute('cloudevent_decode', {}, '')
        self.assertEqual(raised.exception.fault_type, 'VALIDATION')

    def test_decode_rejects_non_finite_numbers_and_duplicate_members(self):
        text = json.dumps(_event())[:-1]
        with self.assertRaisesRegex(ValueError, 'Invalid JSON number'):
            event_contracts.execute('cloudevent_decode', {}, text + ', "data": 1e400}')
        with self.assertRaisesRegex(ValueError, 'Duplicate CloudEvent JSON member type'):
            event_contracts.execute('cloudevent_decode', {}, text + ', "type": "order.deleted"}')
        self.assertEqual(event_contracts.execute('cloudevent_decode', {}, text + ', "data": 1.25}')['data'], 1.25)

    def test_integer_attributes_follow_the_cloudevents_32_bit_range(self):
        self.assertEqual(event_contracts.execute('cloudevent_decode', {}, _event(seq=2 ** 31 - 1))['seq'], 2 ** 31 - 1)
        for value in (2 ** 31, -2 ** 31 - 1):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, '32-bit'):
                event_contracts.execute('cloudevent_decode', {}, _event(seq=value))
        with self.assertRaisesRegex(ValueError, '32-bit'):
            event_contracts.execute('cloudevent_encode', {'eventAttributes': {
                'source': '/orders', 'type': 'order.created', 'seq': 2 ** 40}}, {'id': 1})
        # Event data is not a context attribute and keeps large integers.
        self.assertEqual(event_contracts.execute('cloudevent_decode', {}, _event(data=2 ** 40))['data'], 2 ** 40)

    def test_subject_must_not_be_empty(self):
        with self.assertRaisesRegex(ValueError, 'non-empty'):
            event_contracts.execute('cloudevent_decode', {}, _event(subject=''))


class As2AsynchronousSendTests(unittest.TestCase):
    def test_failed_asynchronous_post_is_not_left_awaiting_an_mdn(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {'MINA_AS2_LEDGER_FILE': str(Path(folder) / 'ledger.sqlite3')}):
            certificate, key = identity(folder, 'A')
            partner_certificate, _ = identity(folder, 'B')
            profile = {'localAs2Id': 'A', 'partnerAs2Id': 'B', 'localCertificateFile': certificate,
                       'localPrivateKeyFile': key, 'partnerCertificateFile': partner_certificate,
                       'receiptAddress': 'qa@example.invalid', 'endpointUrl': 'https://127.0.0.1:1/as2',
                       'receiptMode': 'asynchronous', 'localMdnUrl': 'https://127.0.0.1:2/mdn'}
            lookup = {'messageId': 'failed@mina.invalid', 'direction': 'outbound'}
            with patch.object(trading_partner, '_post', side_effect=ValueError('Partner returned HTTP 500')), \
                    self.assertRaisesRegex(ValueError, 'HTTP 500'):
                trading_partner.execute('as2_send', {'messageId': lookup['messageId']}, X12, 'A', profile)
            self.assertEqual(trading_partner.execute('as2_lookup', lookup, None, 'A', profile)['status'], 'failed')

            # A successful POST still waits for the asynchronous receipt.
            with patch.object(trading_partner, '_post', return_value=({}, b'')):
                sent = trading_partner.execute('as2_send', {'messageId': 'sent@mina.invalid'}, X12, 'A', profile)
            self.assertEqual(sent['status'], 'awaiting_mdn')
            self.assertEqual(trading_partner.execute('as2_lookup', {**lookup, 'messageId': 'sent@mina.invalid'},
                                                     None, 'A', profile)['status'], 'awaiting_mdn')


class EdiEditorDefaultTests(unittest.TestCase):
    def _choices(self, operation, key):
        pages = json.loads(DOCUMENTATION.read_text(encoding='utf-8'))
        pages = pages['pages'] if isinstance(pages, dict) else pages
        page = next(item for item in pages if item.get('operation') == operation)
        for section in page['sections']:
            for block in section['blocks']:
                for row in block.get('rows', []) if block.get('kind') == 'table' else []:
                    if row[0].endswith('\n' + key) and 'Choices:' in row[2]:
                        return [choice.strip() for choice in row[2].split('Choices:', 1)[1].split(',')]
        raise AssertionError(f'{operation} {key} has no documented choices')

    def test_unset_edi_format_and_ack_type_offer_the_runtime_automatic_choice(self):
        # An unset select displays its first option. The runtime auto-detects the
        # EDI format and derives the acknowledgement type from the interchange, so
        # the first option must be the empty automatic choice.
        # The documentation writes the empty choice as (blank).
        self.assertEqual(self._choices('edi_parse', 'ediFormat')[0], '(blank)')
        self.assertEqual(self._choices('edi_ack_create', 'ackType')[0], '(blank)')
        edifact = "UNB+UNOC:3+S+R+250101:1230+1'UNH+1+ORDERS:D:96A:UN'BGM+220'UNT+3+1'UNZ+1+1'"
        self.assertEqual(trading_partner.execute('edi_parse', {'ediFormat': ''}, edifact)['format'], 'edifact')
        ack = trading_partner.execute('edi_ack_create', {'ackType': '', 'ackInterchangeControl': 'A1'}, edifact)
        self.assertEqual(ack['ackType'], 'CONTRL')
        source = Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'main.tsx'
        self.assertIn('key: "ediFormat", label: "EDI interchange format", options: ["", "x12", "edifact"]',
                      source.read_text(encoding='utf-8'))

class CrossFamilyFollowUpTests(unittest.TestCase):
    def test_exact_decimal_is_checked_against_multiple_of(self):
        from decimal import Decimal
        from app.schema_validation import schema_errors
        schema = {'type': 'number', 'multipleOf': 0.01}
        self.assertEqual(schema_errors(Decimal('12.34'), schema), [])
        self.assertEqual(len(schema_errors(Decimal('12.345'), schema)), 1)
        self.assertEqual(schema_errors(12.5, {'type': 'number', 'multipleOf': 0.5}), [])

    def test_sqs_send_sends_utf8_bytes_as_text_and_rejects_other_binary(self):
        client = MagicMock()
        client.send_message.return_value = {'MessageId': 'm1'}
        with patch.object(platform_connectors, '_aws', return_value=client):
            result = platform_connectors._sqs('sqs_send', {'queueUrl': 'https://q'}, 'café'.encode())
            self.assertEqual(result, {'messageId': 'm1'})
            self.assertEqual(client.send_message.call_args.kwargs['MessageBody'], 'café')
            with self.assertRaisesRegex(ValueError, 'UTF-8'):
                platform_connectors._sqs('sqs_send', {'queueUrl': 'https://q'}, b'\xff\xfe')

    def test_basic_operation_pages_do_not_all_describe_external_command(self):
        pages = json.loads(DOCUMENTATION.read_text(encoding='utf-8'))['pages']
        basic = [page for page in pages if page.get('type') == 'basic']
        text = lambda page: json.dumps(page['sections'][0])
        leaking = [page['operation'] for page in basic
                   if page['operation'] != 'external_command' and 'External Command runs an executable' in text(page)]
        self.assertEqual(leaking, [])
        command = next(page for page in basic if page['operation'] == 'external_command')
        self.assertIn('External Command runs an executable', text(command))

if __name__ == '__main__':
    unittest.main()
