"""Studio samples for the email, GraphQL, LDAP, Excel write, security,
data-quality and integration-pattern activities, run for real.

Every offline task runs through the Studio runtime and the exported Python
engine. Server tasks run against local fakes: an SMTP socket stub, a scripted
IMAP double, a local GraphQL http.server and the ldap3 MOCK_SYNC strategy.
No test contacts an external server.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import jwt
import ldap3

from app import directory_connectors, email_connectors
from app.excel_activity import read_excel
from app.models import Project
from app.raw_python import engine_python_files, validate_export_support
from app.runtime import WorkflowRuntime
from app.security_activities import SECRET_FIELDS

try:
    from backend.tests import test_new_connectivity_activities as connectivity
except ImportError:  # Run from backend/tests directly.
    import test_new_connectivity_activities as connectivity

SAMPLES = Path(__file__).resolve().parents[2] / 'frontend' / 'public' / 'samples'
NEW_SAMPLES = ('secure-partner-api', 'signed-document-exchange', 'email-order-intake', 'directory-sync',
               'high-volume-patterns')
# Tasks that need no server; every other task is a documented live task.
OFFLINE_TASKS = {
    'secure-partner-api': ['Run-Offline-Demo'],
    'signed-document-exchange': ['Exchange-Invoice', 'Detect-Tampering'],
    'email-order-intake': ['Process-Sample-Email'],
    'directory-sync': ['Sync-Directory', 'Lookup-Cached-Contacts', 'Invalidate-Cache'],
    'high-volume-patterns': ['Claim-Check-Large-Batch', 'Rate-Limit-Burst', 'Resequence-Order-Events'],
}
NEW_OPERATIONS = {
    'email_send', 'email_receive', 'email_parse', 'graphql_invoke', 'ldap_search', 'ldap_modify',
    'jwt_sign', 'jwt_verify', 'encrypt_payload', 'decrypt_payload', 'sign_payload', 'verify_signature',
    'data_mask', 'validate_document', 'cache_get', 'cache_put', 'cache_delete', 'rate_limit',
    'claim_check_store', 'claim_check_retrieve', 'claim_check_delete', 'resequence', 'excel/write',
}
TEST_PASSWORD = 'test-only-password-0001'


def raw(name):
    return json.loads((SAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def load(name):
    return Project.model_validate(raw(name))


def properties(project, **overrides):
    values = {item.key: item.value for item in project.properties.get(project.active_environment, [])}
    values.update(overrides)
    return values


def run(project, task_id, initial=None, **overrides):
    task = next(task for task in project.tasks if task.id == task_id)
    return asyncio.run(WorkflowRuntime().run(task, initial or {}, {item.id: item for item in project.resources},
                                             properties(project, **overrides), project=project,
                                             environment=project.active_environment))


def operations(project):
    found = set()
    for task in project['tasks']:
        for activity in task['activities']:
            operation = (activity.get('config') or {}).get('operation')
            found.add(f'excel/{operation}' if activity['type'] == 'excel' else operation)
    return found


class SampleTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def completed(self, result):
        self.assertEqual(result.status, 'completed', json.dumps(result.logs[-5:], default=str))
        return result.output


# ------------------------------------------------------------------ catalog and conventions

class CatalogTests(unittest.TestCase):
    def test_new_samples_are_registered_valid_and_cover_every_new_activity(self):
        catalog = {item['id']: item for item in json.loads((SAMPLES / 'catalog.json').read_text(encoding='utf-8'))}
        covered = set()
        for name in NEW_SAMPLES:
            with self.subTest(sample=name):
                entry = catalog[name]
                self.assertEqual(entry['file'], f'/samples/{name}.json')
                self.assertTrue(entry['ready'])
                self.assertTrue(entry['activities'] and entry['description'] and entry['category'])
                project = load(name)
                self.assertEqual(project.name, entry['name'])
                self.assertIn(project.active_task_id, OFFLINE_TASKS[name])
                self.assertTrue(all(task.description for task in project.tasks))
                for task in project.tasks:
                    ids = {activity.id for activity in task.activities}
                    self.assertEqual(len(ids), len(task.activities))
                    for transition in task.transitions:
                        self.assertTrue({transition.source, transition.target} <= ids, transition)
                covered |= operations(raw(name))
        self.assertEqual(NEW_OPERATIONS - covered, set())

    def test_secrets_are_property_bound_demo_values_and_hosts_are_placeholders(self):
        for name in NEW_SAMPLES:
            document = raw(name)
            text = json.dumps(document)
            with self.subTest(sample=name):
                for task in document['tasks']:
                    for activity in task['activities']:
                        config = activity.get('config') or {}
                        fields = SECRET_FIELDS.get(config.get('operation'), ()) + ('maskSecret',)
                        for field in fields:
                            self.assertNotIn(field, config.get('inputMappings') or {})
                            if config.get(field):
                                self.assertRegex(config[field], r'^\$\{properties\.[\w.]+\}$')
                for item in document.get('properties', {}).get('local', []):
                    if item.get('data_type') != 'password' or not item['value']:
                        continue
                    value = item['value']
                    if not re.search('not-for-production', value, re.I):
                        value = base64.b64decode(value).decode('ascii')
                    self.assertRegex(value, '(?i)not-for-production', item['key'])
                hosts = set(re.findall(r'(?:https?|ldaps?)://([^/:"\s]+)', text)) - {'json-schema.org'}
                self.assertTrue(all(host.endswith('example.com') for host in hosts), hosts)
                self.assertNotIn('BEGIN PRIVATE KEY', text)


# ------------------------------------------------------------------ secure partner API

class SecurePartnerApiTests(SampleTestCase):
    def test_offline_demo_verifies_validates_masks_and_encrypts(self):
        project = load('secure-partner-api')
        output = self.completed(run(project, 'Run-Offline-Demo'))
        self.assertEqual((output['status'], output['partner'], output['scope']), ('accepted', 'partner-4711', 'orders:write'))
        masked = output['maskedOrder']
        self.assertEqual(masked['payment']['cardNumber'], '**** **** **** 1111')
        self.assertNotIn('ada@example.com', json.dumps(output))
        self.assertNotIn('7946', masked['customer']['phone'][:-4])
        self.assertEqual(output['maskReport']['byDetector'], {'card': 1, 'email': 1, 'path': 1, 'phone': 2})
        self.assertEqual(output['envelope'].count('.'), 3)
        self.assertEqual(output['partnerView'], masked)

    def test_invalid_order_and_weak_secret_reach_their_catches(self):
        project = load('secure-partner-api')
        bad = {'order': {'orderId': 'X', 'customer': {'email': 'nope'}, 'lines': [{'sku': 'A', 'quantity': 0}]}}
        output = self.completed(run(project, 'Run-Offline-Demo', bad))
        self.assertEqual(output['status'], 'rejected')
        self.assertEqual({(error['path'], error['rule']) for error in output['errors']},
                         {('$.orderId', 'schema'), ('$.lines[0].quantity', 'schema'), ('$.customer.email', 'pattern'),
                          ('$.lines[0].quantity', 'range')})
        output = self.completed(run(project, 'Run-Offline-Demo', **{'partner.jwtSecret': 'short'}))
        self.assertEqual((output['status'], output['faultType']), ('failed', 'SECURITY_CONFIGURATION'))

    def test_graphql_task_sends_masked_order_with_verifiable_bearer_token(self):
        project = load('secure-partner-api')
        secret = properties(project)['partner.jwtSecret']
        with connectivity.GraphQLServer() as server:
            output = self.completed(run(project, 'Call-Partner-GraphQL', **{'partner.graphqlUrl': server.url}))
        self.assertEqual((output['status'], output['statusCode']), ('submitted', 200))
        sent = connectivity.GraphQLHandler.requests[-1]
        self.assertEqual(sent['body']['operationName'], 'SubmitOrder')
        self.assertEqual(sent['body']['variables']['order']['payment']['cardNumber'], '**** **** **** 1111')
        self.assertEqual(output['response']['echo'], sent['body']['variables'])
        token = sent['headers']['authorization'].split(' ', 1)[1]
        claims = jwt.decode(token, secret, algorithms=['HS256'], audience='orders-api')
        self.assertEqual((claims['sub'], claims['scope']), ('partner-4711', 'orders:write'))
        closed = f'http://127.0.0.1:{connectivity.closed_port()}/graphql'
        failed = self.completed(run(project, 'Call-Partner-GraphQL', **{'partner.graphqlUrl': closed}))
        self.assertEqual((failed['status'], failed['faultType']), ('failed', 'HTTP_CONNECTIVITY'))


# ------------------------------------------------------------------ signed document exchange

class SignedDocumentExchangeTests(SampleTestCase):
    def test_exchange_verifies_signature_and_schema(self):
        project = load('signed-document-exchange')
        output = self.completed(run(project, 'Exchange-Invoice'))
        self.assertEqual((output['invoiceId'], output['signatureValid'], output['schemaValid'], output['envelopeAlgorithm']),
                         ('INV-2026-0042', True, True, 'A256GCM'))
        self.assertTrue(output['contentDigest'].startswith('sha256:'))
        invoice = {'invoiceId': 'BAD', 'issuer': 'x', 'buyer': 'y', 'currency': 'XXX', 'issueDate': '2026-12-18',
                   'dueDate': '2026-01-01', 'lines': [{'sku': 'A', 'quantity': 1, 'amount': 1}], 'total': 1}
        report = self.completed(run(project, 'Exchange-Invoice', {'invoice': invoice}))
        self.assertTrue(report['signatureValid'])
        self.assertFalse(report['schemaValid'])
        self.assertEqual({error['path'] for error in report['validationErrors']}, {'$.invoiceId', '$.currency', '$.dueDate'})

    def test_tampering_is_detected(self):
        output = self.completed(run(load('signed-document-exchange'), 'Detect-Tampering'))
        self.assertFalse(output['tamperedSignatureValid'])
        self.assertNotEqual(output['originalDigest'], output['tamperedDigest'])
        self.assertEqual(output['decryptionFault'], 'DECRYPTION_FAILED')

    def test_wrong_key_reaches_the_exchange_catch(self):
        project = load('signed-document-exchange')
        other = base64.b64encode(b'OTHER-TEST-KEY-NOT-FOR-PRODUCT!!').decode()
        task = next(task for task in project.tasks if task.id == 'Exchange-Invoice')
        decrypt = next(activity for activity in task.activities if activity.id == 'Decrypt-As-Receiver')
        decrypt.config['encryptionSecret'] = '${properties.exchange.receiverKey}'
        output = self.completed(run(project, 'Exchange-Invoice', **{'exchange.receiverKey': other}))
        self.assertEqual((output['status'], output['faultType']), ('rejected', 'DECRYPTION_FAILED'))


# ------------------------------------------------------------------ email order intake

class EmailOrderIntakeTests(SampleTestCase):
    def sample_email(self, project):
        task = next(task for task in project.tasks if task.id == 'Process-Sample-Email')
        return next(item.value for item in task.task_variables if item.name == 'sampleEmail')

    def test_offline_parse_archive_and_workbook(self):
        project = load('email-order-intake')
        output = self.completed(run(project, 'Process-Sample-Email', **{'intake.outputDirectory': str(self.folder)}))
        self.assertEqual((output['orderId'], output['from'], output['subject'], output['attachment'], output['lineCount']),
                         ('PO-2001', 'buyer@example.com', 'Purchase order PO-2001', 'order-PO-2001.json', 3))
        self.assertEqual(json.loads((self.folder / 'PO-2001.json').read_text(encoding='utf-8'))['orderId'], 'PO-2001')
        self.assertEqual(Path(output['workbook']['filePath']), self.folder / 'PO-2001.xlsx')
        sheet = read_excel({'filePath': str(self.folder / 'PO-2001.xlsx')})['workbook']['sheets'][0]
        self.assertEqual(sheet['name'], 'Order-Lines')
        self.assertEqual([row['sku'] for row in sheet['rows']], ['WIDGET-7', 'GADGET-3', 'CABLE-1M'])
        # A second run overwrites the same files.
        self.completed(run(project, 'Process-Sample-Email', **{'intake.outputDirectory': str(self.folder)}))

    def test_receive_and_confirm_against_local_imap_and_smtp(self):
        project = load('email-order-intake')
        fake = connectivity.FakeImap
        saved = (fake.mailbox, fake.password, fake.fail, fake.capabilities_list)
        self.addCleanup(lambda: setattr(fake, 'mailbox', saved[0]) or setattr(fake, 'password', saved[1])
                        or setattr(fake, 'fail', saved[2]) or setattr(fake, 'capabilities_list', saved[3]))
        fake.instances, fake.moved, fake.fail = [], [], {}
        fake.capabilities_list = ('IMAP4REV1', 'UIDPLUS', 'MOVE')
        fake.password = TEST_PASSWORD
        fake.mailbox = {7: {'raw': self.sample_email(project).encode('utf-8'), 'flags': set()}}
        overrides = {'mail.imapUsername': 'orders', 'mail.imapPassword': TEST_PASSWORD, 'mail.smtpHost': '127.0.0.1',
                     'mail.smtpSecurity': 'none'}
        with patch.object(email_connectors.imaplib, 'IMAP4_SSL', fake), connectivity.SmtpStub('plain') as stub:
            output = self.completed(run(project, 'Receive-And-Confirm', **overrides, **{'mail.smtpPort': stub.port}))
            self.assertEqual((output['status'], output['orderId'], output['repliedTo']), ('confirmed', 'PO-2001', ['buyer@example.com']))
            self.assertIn('\\Seen', fake.mailbox[7]['flags'])
            self.assertIn(('SEARCH', 'UNSEEN', 'SUBJECT', '"Purchase order"', None), fake.instances[-1].commands)
            reply = email_connectors.execute('email_parse', {}, stub.sessions[-1]['data'].decode('utf-8'))
            self.assertEqual((reply['subject'], reply['from']['address']), ('Order PO-2001 received', 'orders@example.com'))
            self.assertIn('3 lines', reply['text'])
            attachment = reply['attachments'][0]
            self.assertEqual(attachment['name'], 'PO-2001-lines.xlsx')
            workbook = self.folder / 'reply.xlsx'
            workbook.write_bytes(base64.b64decode(attachment['contentBase64']))
            rows = read_excel({'filePath': str(workbook)})['workbook']['sheets'][0]['rows']
            self.assertEqual([row['quantity'] for row in rows], [12, 3, 25])
            # The message is now seen, so the next run finds nothing to confirm.
            output = self.completed(run(project, 'Receive-And-Confirm', **overrides, **{'mail.smtpPort': stub.port}))
            self.assertEqual(output, {'status': 'no-new-orders', 'available': 0})
            self.assertEqual(len([session for session in stub.sessions if session['data']]), 1)
        self.assertNotIn(TEST_PASSWORD, json.dumps(output))

    def test_mail_login_failure_reaches_catch(self):
        project = load('email-order-intake')
        fake = connectivity.FakeImap
        saved = fake.password
        self.addCleanup(setattr, fake, 'password', saved)
        fake.password, fake.fail = 'another-password', {}
        with patch.object(email_connectors.imaplib, 'IMAP4_SSL', fake):
            output = self.completed(run(project, 'Receive-And-Confirm', **{'mail.imapPassword': TEST_PASSWORD}))
        self.assertEqual((output['status'], output['faultType'], output['code']), ('failed', 'EMAIL_AUTHENTICATION', 'LOGIN'))


# ------------------------------------------------------------------ directory sync

class DirectorySyncTests(SampleTestCase):
    def test_sample_entries_sync_lookup_and_invalidate(self):
        project = load('directory-sync')
        self.completed(run(project, 'Invalidate-Cache'))
        self.assertFalse(self.completed(run(project, 'Lookup-Cached-Contacts'))['cacheHit'])
        output = self.completed(run(project, 'Sync-Directory'))
        self.assertEqual((output['usedSampleEntries'], output['contactCount'], output['cacheHit'], output['cacheKey']),
                         (True, 3, True, 'contacts:Sales'))
        self.assertEqual(output['contacts'][0], {'id': 'asmith', 'name': 'Alex Smith', 'email': 'alex.smith@example.com',
                                                 'title': 'Account Executive', 'phone': '+1 555 0100',
                                                 'dn': 'uid=asmith,ou=People,dc=example,dc=com'})
        lookup = self.completed(run(project, 'Lookup-Cached-Contacts'))
        self.assertEqual((lookup['cacheHit'], lookup['contactCount']), (True, 3))
        self.assertEqual(self.completed(run(project, 'Invalidate-Cache')), {'deleted': True, 'cacheHitAfterDelete': False})
        self.assertFalse(self.completed(run(project, 'Lookup-Cached-Contacts'))['cacheHit'])

    def mock_directory(self, project):
        values = properties(project)
        server = ldap3.Server('ldap.example.com', get_info=ldap3.NONE)
        seed = ldap3.Connection(server, user=values['ldap.bindDn'], password=TEST_PASSWORD, client_strategy=ldap3.MOCK_SYNC)
        seed.strategy.add_entry(values['ldap.bindDn'], {'objectClass': ['person'], 'sn': 'reader', 'userPassword': TEST_PASSWORD})
        for uid, name, department in (('dlee', 'Dana Lee', 'Sales'), ('emoss', 'Eli Moss', 'Sales'), ('fkhan', 'Farah Khan', 'Finance')):
            seed.strategy.add_entry(f'uid={uid},{values["ldap.peopleDn"]}', {
                'objectClass': ['inetOrgPerson'], 'uid': uid, 'cn': name, 'sn': name.split()[1], 'title': 'Analyst',
                'mail': f'{uid.upper()}@Example.com', 'telephoneNumber': '+1 555 0199', 'departmentNumber': department})
        for item in (patch.object(directory_connectors, '_STRATEGY', ldap3.MOCK_SYNC),
                     patch.object(directory_connectors, '_server', lambda settings: server)):
            item.start()
            self.addCleanup(item.stop)

    def test_ldap_search_and_modify_against_mock_directory(self):
        project = load('directory-sync')
        self.mock_directory(project)
        live = {'directory.useSampleEntries': False, 'ldap.bindPassword': TEST_PASSWORD}
        output = self.completed(run(project, 'Sync-Directory', {'department': 'Sales'}, **live))
        self.assertFalse(output['usedSampleEntries'])
        # LDAP does not promise an entry order (ldap3's mock directory varies between processes).
        self.assertEqual(sorted((item['id'], item['email']) for item in output['contacts']),
                         [('dlee', 'dlee@example.com'), ('emoss', 'emoss@example.com')])
        finance = self.completed(run(project, 'Sync-Directory', {'department': 'Finance'}, **live))
        self.assertEqual((finance['cacheKey'], [item['id'] for item in finance['contacts']]), ('contacts:Finance', ['fkhan']))
        self.completed(run(project, 'Sync-Directory', {}, **live))
        updated = self.completed(run(project, 'Update-Contact-Title', {'uid': 'dlee', 'title': 'Lead Analyst'}, **live))
        self.assertEqual((updated['updated'], updated['dn'], updated['cacheInvalidated']),
                         (True, 'uid=dlee,ou=People,dc=example,dc=com', True))
        resynced = self.completed(run(project, 'Sync-Directory', {}, **live))
        self.assertEqual({item['id']: item['title'] for item in resynced['contacts']}['dlee'], 'Lead Analyst')
        failed = self.completed(run(project, 'Sync-Directory', {}, **{**live, 'ldap.bindPassword': 'wrong'}))
        self.assertEqual((failed['status'], failed['faultType']), ('failed', 'LDAP_AUTHENTICATION'))
        missing = self.completed(run(project, 'Update-Contact-Title', {'uid': 'ghost'}, **live))
        self.assertEqual((missing['faultType'], missing['code']), ('LDAP_ERROR', 'noSuchObject'))


# ------------------------------------------------------------------ high-volume patterns

class HighVolumePatternTests(SampleTestCase):
    def test_claim_check_stores_retrieves_and_deletes(self):
        project = load('high-volume-patterns')
        output = self.completed(run(project, 'Claim-Check-Large-Batch', **{'patterns.claimDirectory': str(self.folder)}))
        ticket = output['ticket']
        self.assertEqual((ticket['store'], ticket['contentKind'], output['retrievedShipments'], output['claimDeleted']),
                         ('directory', 'json', 120, True))
        self.assertEqual(output['retrievedBytes'], ticket['size'])
        self.assertGreater(ticket['size'], 10000)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_rate_limit_rejects_the_third_call_in_every_run(self):
        project = load('high-volume-patterns')
        for _ in range(2):
            output = self.completed(run(project, 'Rate-Limit-Burst'))
            self.assertEqual((output['limited'], output['secondCallAllowed'], output['faultType']), (True, True, 'RATE_LIMITED'))
            # The wait shrinks by the time the earlier calls took.
            self.assertTrue(4000 <= output['retryAfterMilliseconds'] <= 5000, output['retryAfterMilliseconds'])

    def test_resequencer_releases_in_order_and_flushes_the_gap(self):
        project = load('high-volume-patterns')
        state = str(self.folder / 'resequence.sqlite3')
        for _ in range(2):  # Each run uses a fresh correlation key.
            output = self.completed(run(project, 'Resequence-Order-Events', **{'patterns.stateFile': state}))
            self.assertEqual((output['releasedAfterEvent2'], output['releasedAfterEvent3'], output['bufferedAfterEvent5']), (0, 0, 1))
            self.assertEqual([item['status'] for item in output['releasedAfterEvent1']], ['CREATED', 'PACKED', 'SHIPPED'])
            self.assertEqual([item['status'] for item in output['flushed']], ['DELIVERED'])
            self.assertEqual((output['skipped'], output['nextSequence']), ([{'from': 4, 'to': 4}], 6))


# ------------------------------------------------------------------ exported engine

class ExportedEngineTests(SampleTestCase):
    def export(self, name, overrides):
        project = raw(name)
        validate_export_support(project)
        local = [dict(item, value=overrides.get(item['key'], item['value'])) for item in project['properties']['local']]
        files = engine_python_files(project, {'local': local})
        directory = self.folder / name
        for file, data in files.items():
            target = directory / file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return directory

    def run_engine(self, directory, task_id, payload=None):
        result = subprocess.run([sys.executable, '-B', '-m', 'application.main', '--task', task_id, '--input',
                                 json.dumps(payload or {})], cwd=directory, capture_output=True, text=True, timeout=180,
                                env={**os.environ, 'MINA_MESSAGE_STATE_FILE': str(self.folder / 'state.sqlite3')})
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def test_offline_tasks_run_in_the_exported_engine(self):
        work = self.folder / 'work'
        overrides = {'intake.outputDirectory': str(work / 'intake'), 'patterns.claimDirectory': str(work / 'claims'),
                     'patterns.stateFile': str(work / 'resequence.sqlite3')}
        outputs = {}
        for name in NEW_SAMPLES:
            directory = self.export(name, overrides)
            for task_id in OFFLINE_TASKS[name]:
                with self.subTest(sample=name, task=task_id):
                    outputs[task_id] = self.run_engine(directory, task_id)
        self.assertEqual(outputs['Run-Offline-Demo']['status'], 'accepted')
        self.assertEqual(outputs['Run-Offline-Demo']['partnerView']['payment']['cardNumber'], '**** **** **** 1111')
        self.assertTrue(outputs['Exchange-Invoice']['signatureValid'] and outputs['Exchange-Invoice']['schemaValid'])
        self.assertEqual(outputs['Detect-Tampering']['decryptionFault'], 'DECRYPTION_FAILED')
        self.assertEqual(outputs['Process-Sample-Email']['lineCount'], 3)
        self.assertTrue((work / 'intake' / 'PO-2001.xlsx').is_file())
        self.assertEqual(outputs['Sync-Directory']['contactCount'], 3)
        self.assertEqual(outputs['Claim-Check-Large-Batch']['retrievedShipments'], 120)
        self.assertEqual(outputs['Rate-Limit-Burst']['faultType'], 'RATE_LIMITED')
        self.assertEqual(outputs['Resequence-Order-Events']['nextSequence'], 6)

    def test_exported_engine_runs_graphql_task_against_local_server(self):
        with connectivity.GraphQLServer() as server:
            directory = self.export('secure-partner-api', {'partner.graphqlUrl': server.url})
            output = self.run_engine(directory, 'Call-Partner-GraphQL')
        self.assertEqual((output['status'], output['statusCode']), ('submitted', 200))
        self.assertTrue(connectivity.GraphQLHandler.requests[-1]['headers']['authorization'].startswith('Bearer '))


if __name__ == '__main__':
    unittest.main()
