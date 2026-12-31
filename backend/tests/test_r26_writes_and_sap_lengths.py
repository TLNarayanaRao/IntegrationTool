"""A refused token is renewed for writes, and SAP values that do not fit are reported."""
import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app import http_transport as transport
from app.models import Project
from app.runtime import WorkflowRuntime
from app.sap import SapAdapter, SapFault
from tests.test_execution_parity_paths import act, chain, export_path, run_path, starter
from tests.test_sap_deep_audit import EXTERNAL, FakeWorker


class RenewedTokenTests(unittest.TestCase):
    def setUp(self):
        self.seen, self.tokens, self.answers = [], 0, []
        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(self.answer)))
        client._mina_route_limit, client._mina_lock, client._mina_routes = 2, threading.Lock(), {}
        self.enterContext(patch.object(transport, 'client_for', return_value=client))
        self.enterContext(patch.object(transport, '_TOKENS', {}))

    def answer(self, request):
        if request.url.path == '/token':
            self.tokens += 1
            return httpx.Response(200, json={'access_token': f't{self.tokens}', 'expires_in': 3600})
        self.seen.append((request.method, request.url.path, request.headers.get('authorization'), request.read()))
        answer = self.answers.pop(0) if self.answers else 200
        return answer if isinstance(answer, httpx.Response) else httpx.Response(answer, json={})

    def send(self, method='POST', **config):
        return transport.request({'url': 'https://test.invalid/orders', 'method': method, 'body': {'id': 1}, 'authentication': 'oauth2',
                                  'oauthClientId': 'c', 'oauthClientSecret': 's', 'oauthTokenUrl': 'https://test.invalid/token', **config})

    def test_a_write_refused_with_401_is_sent_once_more_with_a_new_token_and_the_same_body(self):
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                self.seen.clear()
                self.answers = [401]
                self.assertEqual(self.send(method)['statusCode'], 200)
                self.assertEqual(len(self.seen), 2)
                self.assertNotEqual(self.seen[0][2], self.seen[1][2])
                self.assertEqual([entry[3] for entry in self.seen], [b'{"id":1}'] * 2)

    def test_a_file_upload_is_read_again_from_the_start(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, 'big.bin')
            source.write_bytes(b'0123456789' * 50000)
            self.answers = [401]
            self.assertEqual(self.send(body=str(source), bodyType='file')['statusCode'], 200)
            self.assertEqual([len(entry[3]) for entry in self.seen], [500000, 500000])

    def test_a_second_401_ends_the_request(self):
        self.answers = [401, 401, 401]
        with self.assertRaises(transport.HTTPFault) as raised:
            self.send(retryCount=3)
        self.assertEqual((raised.exception.status, len(self.seen)), (401, 2))

    def test_no_other_status_repeats_a_write(self):
        for status in (403, 500, 503):
            with self.subTest(status=status):
                self.seen.clear()
                self.answers = [status]
                with self.assertRaises(transport.HTTPFault):
                    self.send()
                self.assertEqual(len(self.seen), 1)

    def test_a_write_that_was_accepted_and_redirected_is_not_sent_again(self):
        self.answers = [httpx.Response(303, headers={'location': 'https://test.invalid/orders/1'}), 401]
        with self.assertRaises(transport.HTTPFault) as raised:
            self.send(followRedirects=True)
        self.assertEqual(raised.exception.status, 401)
        self.assertEqual([entry[0] for entry in self.seen], ['POST', 'GET'])

    def test_the_401_itself_is_reported_when_no_new_token_can_be_requested(self):
        self.answers = [401]
        with self.assertRaises(transport.HTTPFault) as raised:
            self.send(oauthGrantType='authorization_code', oauthAuthorizationCode='once')
        self.assertEqual((raised.exception.status, len(self.seen), self.tokens), (401, 1, 1))
        self.assertNotIn('token', str(raised.exception).lower())

    def test_the_renewal_can_be_switched_off(self):
        self.answers = [401]
        with self.assertRaises(transport.HTTPFault):
            self.send(renewRejectedSession=False)
        self.assertEqual(len(self.seen), 1)


PARTNER = {'idocType': 'ORDERS05', 'segments': [{'SEGMENTTYP': 'E1EDKA1', 'SEGMENTDEF': 'E2EDKA1003', 'SEGLEN': '48'}],
           'fields': [{'SEGMENTTYP': 'E1EDKA1', 'FIELDNAME': 'PARVW', 'BYTE_FIRST': '64', 'BYTE_LAST': '66'},
                      {'SEGMENTTYP': 'E1EDKA1', 'FIELDNAME': 'NAME1', 'BYTE_FIRST': '67', 'BYTE_LAST': '101'},
                      {'SEGMENTTYP': 'E1EDKA1', 'FIELDNAME': 'PSTLZ', 'BYTE_FIRST': '102', 'BYTE_LAST': '111'}]}


def order(*names, sender='SHOP'):
    rows = ''.join(f'<E1EDKA1 SEGMENT="1"><PARVW>AG</PARVW><NAME1>{name}</NAME1></E1EDKA1>' for name in names)
    return f'<ORDERS05><IDOC><EDI_DC40><SNDPRN>{sender}</SNDPRN></EDI_DC40>{rows}</IDOC></ORDERS05>'


class LongSapValueTests(unittest.TestCase):
    def render(self, payload, operation='idoc_renderer', **config):
        warnings = []
        output = SapAdapter().execute(operation, {'mode': 'mock', 'idocType': 'ORDERS05', 'selectedIdoc': PARTNER, '_activityWarnings': warnings, **config}, payload)
        return output, warnings

    def test_a_cut_value_is_named_with_its_segment_field_and_lengths_but_not_shown(self):
        secret = 'Zacharias ' * 5
        output, warnings = self.render(order(secret.strip(), 'Short', 'x' * 40))
        self.assertEqual(output['rawIDoc']['data'][0]['SDATA'][3:38], secret[:35])
        self.assertEqual(len(warnings), 1)
        self.assertIn('segment E1EDKA1, field NAME1: 49 characters or bytes, SAP keeps 35 (2 times)', warnings[0])
        self.assertNotIn('Zach', warnings[0])

    def test_values_that_fit_give_no_warning(self):
        for name in ('x' * 35, 'y' * 30 + ' ' * 20, '', '\u00fc' * 35, '\U0001F339' * 17):
            with self.subTest(name=name):
                self.assertEqual(self.render(order(name))[1], [])

    def test_length_counts_as_sap_counts(self):
        self.assertIn('36 characters or bytes, SAP keeps 35', self.render(order('\U0001F339' * 18))[1][0])
        self.assertIn('36 characters or bytes, SAP keeps 35', self.render(order('\u00fc' * 36), idocEncoding='windows-1252')[1][0])
        self.assertEqual(self.render(order('\u00fc' * 35), idocEncoding='windows-1252')[1], [])

    def test_a_long_control_record_value_is_reported(self):
        self.assertIn('segment EDI_DC40, field SNDPRN: 14 characters or bytes, SAP keeps 10', self.render(order('A', sender='WAREHOUSE_EAST'))[1][0])

    def test_fail_stops_the_idoc_before_it_is_sent(self):
        worker = FakeWorker()
        with patch('app.sap.start_sap_worker', return_value=worker):
            config = {**EXTERNAL, 'idocType': 'ORDERS05', 'selectedIdoc': PARTNER}
            with self.assertRaises(SapFault) as raised:
                SapAdapter().execute('post_idoc', {**config, 'longValuePolicy': 'Fail'}, order('x' * 36))
            self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_IDOC_RENDER', 'VALUE_TOO_LONG'))
            self.assertIn('was not sent', str(raised.exception))
            self.assertEqual(raised.exception.details['longValues'], [{'segment': 'E1EDKA1', 'field': 'NAME1', 'count': 1, 'length': 36, 'maximum': 35}])
            self.assertEqual(worker.calls, [])
            SapAdapter().execute('post_idoc', config, order('x' * 36))  # default: as before
            self.assertEqual(len(worker.calls), 1)
        with self.assertRaisesRegex(SapFault, '"Cut and warn" or "Fail"'):
            self.render(order('x' * 36), longValuePolicy='Maybe')

    def test_studio_run_and_the_exported_engine_warn_in_the_job_log_or_fail(self):
        def build(policy):
            render = act('render', 'sap', operation='idoc_renderer', resourceId='sap', idocType='ORDERS05', selectedIdoc=PARTNER,
                         payload=order('x' * 40), **({'longValuePolicy': policy} if policy else {}))
            return Project.model_validate({'id': 'p', 'name': 'P', 'resources': [{'id': 'sap', 'name': 'SAP', 'type': 'sap', 'config': {'mode': 'mock'}}],
                                           'tasks': [starter('main', [act('start', 'start'), render, act('end', 'end')], chain('start', 'render', 'end')).model_dump()]})
        project = build(None)
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, {item.id: item for item in project.resources}, {}, project=project))
        warnings = [entry for entry in result.logs if entry['level'] == 'WARN']
        self.assertEqual(result.status, 'completed')
        self.assertEqual([(entry['kind'], entry['message'].split(':')[0]) for entry in warnings], [('dataLoss', 'render')])
        for policy, status in ((None, 'completed'), ('Fail', 'failed')):
            with self.subTest(policy=policy):
                project = build(policy)
                studio = asyncio.run(run_path(project, 'main', {}))
                self.assertEqual(studio['status'], status)
                self.assertEqual(export_path(project, [['main', {}]]), [studio])


if __name__ == '__main__':
    unittest.main()
