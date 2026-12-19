"""Email, GraphQL, LDAP and Excel write activities, run for real.

SMTP uses a socket server in a thread (plain, STARTTLS and implicit TLS with a
test CA), IMAP a scripted imaplib double, GraphQL a local http.server, LDAP the
ldap3 MOCK_SYNC strategy, and Excel real .xlsx files read back by Read Excel
Workbook. Every fault is raised through the Studio runtime to a typed Catch,
and the exported Python engine runs the same activities. No test contacts an
external server.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import ipaddress
import json
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import ldap3

from app import directory_connectors, email_connectors
from app.excel_activity import read_excel, write_excel
from app.graphql_connector import execute as graphql_execute
from app.models import Activity, Project, SharedResource, TaskDefinition, Transition
from app.runtime import WorkflowRuntime

PASSWORD = 'S3cret-Pa55-do-not-log'


# ----------------------------------------------------------------- fixtures

def _certificates(directory):
    """Write a test CA and a localhost server certificate signed by it."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = dt.datetime.now(dt.timezone.utc)
    ca_key, leaf_key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'MINA Test CA')])
    ca_ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
          .not_valid_after(now + dt.timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                                       encipher_only=False, decipher_only=False), critical=True)
          .add_extension(ca_ski, critical=False).sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')]))
            .issuer_name(ca_name).public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),
                                                        x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    paths = {name: str(Path(directory) / f'{name}.pem') for name in ('ca', 'cert', 'key')}
    Path(paths['ca']).write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    Path(paths['cert']).write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    Path(paths['key']).write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                          serialization.NoEncryption()))
    return paths


TEMP = tempfile.TemporaryDirectory()
CERTS = None


def setUpModule():
    global CERTS
    CERTS = _certificates(TEMP.name)


def tearDownModule():
    TEMP.cleanup()


def server_context():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(CERTS['cert'], CERTS['key'])
    return context


def closed_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class SmtpStub:
    """Minimal ESMTP server that records the exact bytes it receives."""

    def __init__(self, mode='plain', users=None, reject=(), starttls=True):
        self.mode, self.users, self.reject, self.offer_starttls = mode, users or {}, reject, starttls
        self.sessions, self.errors = [], []
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def close(self):
        self.listener.close()
        self.thread.join(5)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def serve(self):
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            holder = [connection]
            try:
                self.handle(holder)
            except (OSError, ssl.SSLError, ValueError) as error:
                self.errors.append(error)
            finally:
                for item in holder:
                    item.close()

    def handle(self, holder):
        connection = holder[0]
        connection.settimeout(10)
        session = {'tls': False, 'auth': None, 'from': None, 'rcpt': [], 'data': None, 'commands': []}
        self.sessions.append(session)
        if self.mode == 'ssl':
            connection = server_context().wrap_socket(connection, server_side=True)
            holder.append(connection)
            session['tls'] = True
        reader = connection.makefile('rb')

        def send(line):
            connection.sendall(line.encode() + b'\r\n')
        send('220 stub.test ESMTP')
        while True:
            line = reader.readline()
            if not line:
                return
            text = line.rstrip(b'\r\n').decode('utf-8', 'replace')
            session['commands'].append(text)
            verb = text.split(' ', 1)[0].upper()
            if verb in ('EHLO', 'HELO'):
                lines = ['stub.test', '8BITMIME', 'SMTPUTF8', 'SIZE 100000000']
                if self.users:
                    lines.append('AUTH PLAIN')
                if self.mode == 'starttls' and self.offer_starttls and not session['tls']:
                    lines.append('STARTTLS')
                for index, item in enumerate(lines):
                    send(('250 ' if index == len(lines) - 1 else '250-') + item)
            elif verb == 'STARTTLS':
                send('220 2.0.0 ready')
                connection = server_context().wrap_socket(connection, server_side=True)
                holder.append(connection)
                reader = connection.makefile('rb')
                session['tls'] = True
            elif verb == 'AUTH':
                _, user, password = base64.b64decode(text.split()[2]).split(b'\0')
                if self.users.get(user.decode()) == password.decode():
                    session['auth'] = user.decode()
                    send('235 2.7.0 accepted')
                else:
                    send('535 5.7.8 authentication failed')
            elif verb == 'MAIL':
                session['from'] = text[text.index('<') + 1:text.index('>')]
                send('250 2.1.0 ok')
            elif verb == 'RCPT':
                address = text[text.index('<') + 1:text.index('>')]
                if any(item in address for item in self.reject):
                    send('550 5.1.1 mailbox unavailable')
                else:
                    session['rcpt'].append(address)
                    send('250 2.1.5 ok')
            elif verb == 'DATA':
                send('354 end with .')
                chunks = []
                while (chunk := reader.readline()) not in (b'.\r\n', b''):
                    chunks.append(chunk[1:] if chunk.startswith(b'..') else chunk)
                session['data'] = b''.join(chunks)
                send('250 2.0.0 queued')
            elif verb in ('RSET', 'NOOP'):
                send('250 2.0.0 ok')
            elif verb == 'QUIT':
                send('221 2.0.0 bye')
                return
            else:
                send('502 5.5.2 unknown command')


class FakeImap:
    """imaplib.IMAP4_SSL double with UID SEARCH, FETCH, STORE, MOVE and EXPUNGE."""
    instances = []
    mailbox = {}
    capabilities_list = ('IMAP4REV1', 'UIDPLUS', 'MOVE')
    password = PASSWORD
    fail = {}

    def __init__(self, host, port, ssl_context=None, timeout=None):
        self.host, self.port, self.ssl_context, self.timeout = host, port, ssl_context, timeout
        self.capabilities = self.capabilities_list
        self.commands, self.literal, self.readonly = [], None, None
        FakeImap.instances.append(self)

    def login(self, user, password):
        self.commands.append(('LOGIN', user))
        if password != self.password:
            raise email_connectors.imaplib.IMAP4.error(b'[AUTHENTICATIONFAILED] Invalid credentials')
        return 'OK', [b'LOGIN completed']

    def select(self, mailbox, readonly=False):
        self.commands.append(('SELECT', mailbox, readonly))
        self.readonly = readonly
        if self.fail.get('select'):
            return 'NO', [b'Mailbox does not exist']
        return 'OK', [str(len(self.mailbox)).encode()]

    def uid(self, command, *args):
        self.commands.append((command, *args, self.literal))
        if command == 'SEARCH':
            self.literal = None
            uids = [uid for uid, item in self.mailbox.items() if 'UNSEEN' not in args or '\\Seen' not in item['flags']]
            return 'OK', [' '.join(str(uid) for uid in uids).encode()]
        uid = int(args[0])
        item = self.mailbox.get(uid)
        if command == 'FETCH':
            if item is None:
                return 'OK', [None]
            if args[1] == '(RFC822.SIZE)':
                return 'OK', [f'1 (UID {uid} RFC822.SIZE {len(item["raw"])})'.encode()]
            return 'OK', [(f'1 (UID {uid} BODY[] {{{len(item["raw"])}}}'.encode(), item['raw']), b')']
        if command == 'STORE':
            if self.fail.get('store'):
                return 'NO', [b'STORE failed']
            item['flags'].add(args[2].strip('()'))
            return 'OK', [b'stored']
        if command in ('MOVE', 'COPY'):
            FakeImap.moved.append((uid, args[1]))
            if command == 'MOVE':
                del self.mailbox[uid]
            return 'OK', [b'done']
        if command == 'EXPUNGE':
            del self.mailbox[uid]
            return 'OK', [b'expunged']
        return 'BAD', [b'unknown']

    def logout(self):
        self.commands.append(('LOGOUT',))
        return 'BYE', [b'']


class GraphQLHandler(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['content-length'])))
        GraphQLHandler.requests.append({'path': self.path, 'headers': {key.lower(): value for key, value in self.headers.items()},
                                        'body': body})
        query = body['query']
        status, content_type = 200, 'application/json'
        if 'serverFault' in query:
            status, response = 500, {'errors': [{'message': 'internal'}]}
        elif 'notGraphQL' in query:
            content_type, response = 'text/html', '<html>login</html>'
        elif 'partial' in query:
            response = {'data': {'order': {'id': '1'}, 'customer': None},
                        'errors': [{'message': 'Customer not authorized', 'path': ['customer'],
                                    'extensions': {'code': 'FORBIDDEN'}}]}
        elif 'invalid' in query:
            response = {'errors': [{'message': 'Cannot query field "x"', 'extensions': {'code': 'GRAPHQL_VALIDATION_FAILED'}},
                                   {'message': 'second'}]}
        else:
            response = {'data': {'echo': body.get('variables') or {}, 'operation': body.get('operationName'),
                                 'greeting': 'héllo ✓'}, 'extensions': {'cost': 3}}
        payload = (response if isinstance(response, str) else json.dumps(response)).encode()
        self.send_response(status)
        self.send_header('content-type', content_type)
        self.send_header('content-length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class GraphQLServer:
    def __enter__(self):
        GraphQLHandler.requests = []
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), GraphQLHandler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/graphql'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


# ------------------------------------------------------------- runtime helpers

def flow(activity, *catch_types):
    """Start -> activity -> End, plus a typed Catch -> End route per fault type."""
    activities = [Activity(id='start', type='start', name='Start'), activity,
                  Activity(id='end', type='end', name='End', config={'inputMappings': {'result': '${last}'}})]
    transitions = [Transition(id='a', source='start', target=activity.id), Transition(id='b', source=activity.id, target='end')]
    for index, fault_type in enumerate(catch_types):
        activities += [Activity(id=f'catch{index}', type='catch', name=f'Catch {fault_type}',
                                config={'operation': 'catch', 'catchAll': False, 'errorType': fault_type}),
                       Activity(id=f'handled{index}', type='end', name=f'Handled {index}', config={'inputMappings': {
                           'type': f'${{catch{index}.type}}', 'code': f'${{catch{index}.code}}',
                           'message': f'${{catch{index}.message}}', 'details': f'${{catch{index}.details}}'}})]
        transitions.append(Transition(id=f'h{index}', source=f'catch{index}', target=f'handled{index}'))
    return TaskDefinition(id='main', name='main', kind='starter', activities=activities, transitions=transitions)


def run_flow(task, resources=()):
    resources = {resource.id: resource for resource in resources}
    project = Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [task.model_dump()],
                                      'resources': [resource.model_dump() for resource in resources.values()]})
    return asyncio.run(WorkflowRuntime().run(task, {}, resources, {}, project=project))


def basic(operation, **config):
    return Activity(id='act', type='basic', name='Act', config={'operation': operation, **config})


def smtp_resource(port, **config):
    return SharedResource(id='smtp1', type='smtp', name='SMTP', config={'host': '127.0.0.1', 'port': port, **config})


def ldap_resource(**config):
    return SharedResource(id='ldap1', type='ldap', name='LDAP', config={
        'url': 'ldaps://directory.test', 'bindDn': 'cn=admin,dc=example,dc=com', 'bindPassword': PASSWORD,
        'baseDn': 'dc=example,dc=com', **config})


class RuntimeAssertions(unittest.TestCase):
    def assertFault(self, call, fault_type, code=None):
        # MinaFault, or the HTTP transport's HTTPFault for HTTP_* failures.
        with self.assertRaises(Exception) as raised:
            call()
        self.assertEqual(getattr(raised.exception, 'fault_type', None), fault_type, repr(raised.exception))
        if code is not None:
            self.assertEqual(raised.exception.code, code, str(raised.exception))
        details = getattr(raised.exception, 'details', {})
        self.assertNotIn(PASSWORD, str(raised.exception) + json.dumps(details, default=str))
        return raised.exception

    def assertCaught(self, task, fault_type, resources=(), code=None):
        result = run_flow(task, resources)
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['type'], fault_type, result.output)
        if code is not None:
            self.assertEqual(result.output['code'], code, result.output)
        self.assertNotIn(PASSWORD, json.dumps(result.logs, default=str) + json.dumps(result.output, default=str))
        return result.output


# --------------------------------------------------------------------- SMTP

class EmailSendTests(RuntimeAssertions):
    def send(self, stub, connection=None, **cfg):
        settings = {'host': '127.0.0.1', 'port': stub.port, 'security': stub.mode if stub.mode != 'plain' else 'none',
                    'caFile': CERTS['ca'], 'timeoutSeconds': 5, **(connection or {})}
        return email_connectors.execute('email_send', {'from': 'Orders <orders@example.test>', **cfg}, None, 'smtp', settings)

    def test_starttls_auth_delivers_exact_mime_with_bcc_hidden(self):
        attachment = bytes(range(256)) * 40
        with SmtpStub('starttls', users={'mailer': PASSWORD}) as stub:
            result = self.send(stub, {'username': 'mailer', 'password': PASSWORD},
                               to=['Zoë Müller <zoe@example.test>', {'name': 'Ops', 'address': 'ops@example.test'}],
                               cc='audit@example.test', bcc='hidden@example.test', subject='Ordre n° 42 ✓',
                               textBody='Hello Zoë\n.leading dot line\n', htmlBody='<p>Hello <b>Zoë</b></p>',
                               attachments=[{'name': 'C:\\tmp\\report.bin', 'contentBase64': base64.b64encode(attachment).decode()},
                                            {'name': 'notes.txt', 'contentType': 'text/plain', 'contentBase64': base64.b64encode('ünïcode'.encode()).decode()}],
                               headers={'X-Correlation-ID': 'abc-123'})
        session = stub.sessions[-1]
        self.assertTrue(session['tls'])
        self.assertEqual(session['auth'], 'mailer')
        self.assertEqual(session['from'], 'orders@example.test')
        self.assertEqual(session['rcpt'], ['zoe@example.test', 'ops@example.test', 'audit@example.test', 'hidden@example.test'])
        self.assertEqual(result['accepted'], session['rcpt'])
        self.assertEqual((result['rejected'], result['recipientCount']), ([], 4))
        self.assertNotIn(b'hidden@example.test', session['data'])
        self.assertNotIn(b'Bcc', session['data'])
        self.assertNotIn(PASSWORD.encode(), session['data'])
        parsed = message_from_bytes(session['data'], policy=policy.default)
        self.assertEqual(parsed['Message-ID'], result['messageId'])
        self.assertEqual(str(parsed['Subject']), 'Ordre n° 42 ✓')
        self.assertEqual(parsed['X-Correlation-ID'], 'abc-123')
        # SMTP wire format uses CRLF; the dot-stuffed line arrives intact.
        self.assertEqual(parsed.get_body(('plain',)).get_content(), 'Hello Zoë\r\n.leading dot line\r\n')
        self.assertIn('<b>Zoë</b>', parsed.get_body(('html',)).get_content())
        files = {part.get_filename(): part.get_payload(decode=True) for part in parsed.iter_attachments()}
        self.assertEqual(files, {'report.bin': attachment, 'notes.txt': 'ünïcode'.encode()})
        # The same bytes parse back through Parse Email.
        parsed_again = email_connectors.execute('email_parse', {}, session['data'].decode('utf-8'))
        self.assertEqual(parsed_again['to'][0], {'name': 'Zoë Müller', 'address': 'zoe@example.test'})
        self.assertEqual(parsed_again['attachmentCount'], 2)

    def test_implicit_tls_and_file_attachment_and_partial_rejection(self):
        path = Path(TEMP.name) / 'invoice.pdf'
        path.write_bytes(b'%PDF-1.7 test')
        with SmtpStub('ssl', reject=('nobody',)) as stub:
            result = self.send(stub, to=['ok@example.test', 'nobody@example.test'], subject='Invoice',
                               textBody='attached', attachments=[{'filePath': str(path)}])
        self.assertEqual(result['accepted'], ['ok@example.test'])
        self.assertEqual(result['rejected'], [{'address': 'nobody@example.test', 'code': 550, 'message': '5.1.1 mailbox unavailable'}])
        attachment = next(message_from_bytes(stub.sessions[-1]['data'], policy=policy.default).iter_attachments())
        self.assertEqual((attachment.get_filename(), attachment.get_content_type()), ('invoice.pdf', 'application/pdf'))

    def test_international_address_uses_smtputf8_and_large_body(self):
        body = 'x' * 2_000_000
        with SmtpStub('plain') as stub:
            result = self.send(stub, to='josé@exämple.test', subject='Grüße', textBody=body)
        session = stub.sessions[-1]
        self.assertIn('SMTPUTF8', session['commands'][1])
        self.assertEqual(session['rcpt'], ['josé@exämple.test'])
        self.assertGreater(result['sizeBytes'], 2_000_000)
        self.assertEqual(message_from_bytes(session['data'], policy=policy.default).get_content().rstrip('\r\n'), body)

    def test_header_injection_and_invalid_input_are_rejected_before_connecting(self):
        settings = {'host': '127.0.0.1', 'port': closed_port(), 'security': 'none'}
        cases = [({'to': 'a@example.test', 'subject': 'Hi\r\nBcc: victim@example.test'}, 'HEADER_INJECTION'),
                 ({'to': 'a@example.test\nBcc: victim@example.test'}, 'HEADER_INJECTION'),
                 ({'to': 'a@example.test', 'headers': {'X-Test': 'ok\r\nBcc: v@example.test'}}, 'HEADER_INJECTION'),
                 ({'to': 'a@example.test', 'headers': {'X Bad': 'v'}}, 'HEADER_INJECTION'),
                 ({'to': 'a@example.test', 'headers': {'Bcc': 'v@example.test'}}, 'RESERVED_HEADER'),
                 ({'to': {'name': 'Eve\r\nBcc: x@example.test', 'address': 'eve@example.test'}}, 'HEADER_INJECTION'),
                 ({'to': 'not-an-address'}, 'INVALID_ADDRESS'),
                 ({}, 'MISSING_RECIPIENT'),
                 ({'to': 'a@example.test', 'attachments': [{'name': 'x', 'contentBase64': '!!'}]}, 'INVALID_BASE64'),
                 ({'to': 'a@example.test', 'attachments': [{'name': 'x', 'contentBase64': 'QQ==', 'filePath': 'x'}]}, 'ATTACHMENT_SOURCE'),
                 ({'to': 'a@example.test', 'maxAttachmentBytes': 2, 'attachments': [{'name': 'x', 'contentBase64': 'QUFB'}]}, 'ATTACHMENT_TOO_LARGE'),
                 ({'to': 'a@example.test', 'maxMessageBytes': 1024, 'textBody': 'x' * 5000}, 'MESSAGE_TOO_LARGE')]
        for cfg, code in cases:
            with self.subTest(code=code, cfg=cfg):
                self.assertFault(lambda: email_connectors.execute('email_send', {'from': 'o@example.test', **cfg}, None, 'smtp', settings),
                                 'VALIDATION', code)
        self.assertFault(lambda: email_connectors.execute('email_send', {'to': 'a@example.test'}, None, None, None), 'VALIDATION', 'CONNECTION_REQUIRED')
        self.assertFault(lambda: email_connectors.execute('email_send', {'to': 'a@example.test'}, None, 'imap', settings), 'VALIDATION', 'CONNECTION_TYPE')
        self.assertFault(lambda: email_connectors.execute('email_send', {'from': 'o@example.test', 'to': 'a@example.test'}, None, 'smtp',
                                                          {**settings, 'username': 'u', 'password': PASSWORD}), 'VALIDATION', 'PLAINTEXT_CREDENTIALS')

    def test_transport_and_server_faults(self):
        with SmtpStub('starttls', users={'mailer': 'right'}) as stub:
            self.assertFault(lambda: self.send(stub, {'username': 'mailer', 'password': PASSWORD}, to='a@example.test'),
                             'EMAIL_AUTHENTICATION', '535')
            # TLS verification stays on: the test CA is not trusted without caFile.
            self.assertFault(lambda: self.send(stub, {'caFile': ''}, to='a@example.test'), 'EMAIL_SEND', 'TLS_VERIFICATION')
        with SmtpStub('starttls', starttls=False) as stub:
            self.assertFault(lambda: self.send(stub, to='a@example.test'), 'EMAIL_SEND', 'STARTTLS_UNAVAILABLE')
        with SmtpStub('plain', reject=('a@', 'b@')) as stub:
            error = self.assertFault(lambda: self.send(stub, to=['a@example.test', 'b@example.test']), 'EMAIL_SEND', 'RECIPIENTS_REFUSED')
            self.assertEqual([item['address'] for item in error.details['rejected']], ['a@example.test', 'b@example.test'])
        self.assertFault(lambda: email_connectors.execute('email_send', {'from': 'o@example.test', 'to': 'a@example.test'}, None, 'smtp',
                                                          {'host': '127.0.0.1', 'port': closed_port(), 'security': 'none', 'timeoutSeconds': 5}),
                         'EMAIL_SEND', 'CONNECTION')
        silent = socket.create_server(('127.0.0.1', 0))
        try:
            self.assertFault(lambda: email_connectors.execute('email_send', {'from': 'o@example.test', 'to': 'a@example.test'}, None, 'smtp',
                                                              {'host': '127.0.0.1', 'port': silent.getsockname()[1], 'security': 'none', 'timeoutSeconds': 1}),
                             'EMAIL_SEND', 'TIMEOUT')
        finally:
            silent.close()

    def test_runtime_typed_catch_and_property_bound_password(self):
        with SmtpStub('starttls', users={'mailer': 'other'}) as stub:
            resource = smtp_resource(stub.port, security='starttls', caFile=CERTS['ca'], username='mailer', password=PASSWORD,
                                     fromAddress='orders@example.test', timeoutSeconds=5)
            output = self.assertCaught(flow(basic('email_send', resourceId='smtp1', subject='x',
                                                  inputMappings={'to': '"a@example.test"'}), 'EMAIL_SEND', 'EMAIL_AUTHENTICATION'),
                                       'EMAIL_AUTHENTICATION', [resource], '535')
            self.assertIn('rejected the credentials', output['message'])
        self.assertCaught(flow(basic('email_send', resourceId='smtp1', subject='a\nb', to='a@example.test', **{'from': 'o@example.test'}), 'VALIDATION'),
                          'VALIDATION', [smtp_resource(1)], 'HEADER_INJECTION')
        with SmtpStub('plain') as stub:
            result = run_flow(flow(basic('email_send', resourceId='smtp1', subject='Run', textBody='body',
                                         inputMappings={'to': '"run@example.test"'})),
                              [smtp_resource(stub.port, security='none', fromAddress='orders@example.test')])
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['accepted'], ['run@example.test'])


# --------------------------------------------------------------------- IMAP

def eml(uid, subject='Hello', body='Body text', attachment=None, sender='Alice <alice@example.test>'):
    from email.message import EmailMessage
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = sender, 'inbox@example.test', subject
    message['Message-ID'] = f'<m{uid}@example.test>'
    message['Date'] = 'Tue, 01 Dec 2026 10:15:00 +0100'
    message.set_content(body)
    message.add_alternative(f'<p>{body}</p>', subtype='html')
    if attachment:
        message.add_attachment(attachment, maintype='application', subtype='octet-stream', filename='data.bin')
    return message.as_bytes()


class EmailReceiveTests(RuntimeAssertions):
    def setUp(self):
        FakeImap.instances, FakeImap.moved, FakeImap.fail = [], [], {}
        FakeImap.capabilities_list = ('IMAP4REV1', 'UIDPLUS', 'MOVE')
        FakeImap.mailbox = {3: {'raw': eml(3, 'Third'), 'flags': set()},
                            1: {'raw': eml(1, 'Grüße', attachment=b'\x00\x01' * 10), 'flags': set()},
                            2: {'raw': eml(2, 'Seen'), 'flags': {'\\Seen'}},
                            4: {'raw': eml(4, 'Big', body='y' * 5000), 'flags': set()}}
        self.patch = patch.object(email_connectors.imaplib, 'IMAP4_SSL', FakeImap)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def receive(self, **cfg):
        settings = {'host': 'imap.example.test', 'username': 'inbox', 'password': PASSWORD, 'timeoutSeconds': 5}
        return email_connectors.execute('email_receive', cfg, None, 'imap', settings)

    def test_unseen_oldest_first_mark_seen_with_limits(self):
        result = self.receive(maxMessages=2, maxMessageBytes=4096)
        self.assertEqual([item['uid'] for item in result['messages']], ['1', '3'])
        self.assertEqual((result['available'], result['count']), (3, 2))
        first = result['messages'][0]
        self.assertEqual((first['subject'], first['from']['address'], first['text'].strip(), first['html'].strip()),
                         ('Grüße', 'alice@example.test', 'Body text', '<p>Body text</p>'))
        self.assertEqual(first['date'], '2026-12-01T10:15:00+01:00')
        self.assertEqual(base64.b64decode(first['attachments'][0]['contentBase64']), b'\x00\x01' * 10)
        self.assertEqual(first['postAction'], 'marked_seen')
        self.assertIn('\\Seen', FakeImap.mailbox[1]['flags'])
        client = FakeImap.instances[-1]
        self.assertEqual(client.commands[1], ('SELECT', '"INBOX"', False))
        self.assertIn(('SEARCH', 'UNSEEN', None), client.commands)
        self.assertIsInstance(client.ssl_context, ssl.SSLContext)
        self.assertEqual(client.ssl_context.verify_mode, ssl.CERT_REQUIRED)
        # The oversize message is reported, not returned, and left unread.
        result = self.receive(maxMessageBytes=4096)
        self.assertEqual(result['skipped'][0]['uid'], '4')
        self.assertNotIn('\\Seen', FakeImap.mailbox[4]['flags'])

    def test_none_is_read_only_and_never_changes_the_mailbox(self):
        result = self.receive(postAction='none', unseenOnly=False, includeAttachmentContent=False)
        self.assertEqual(result['count'], 4)
        self.assertEqual(FakeImap.instances[-1].commands[1], ('SELECT', '"INBOX"', True))
        self.assertFalse(any(command[0] in ('STORE', 'MOVE', 'EXPUNGE', 'COPY') for command in FakeImap.instances[-1].commands))
        self.assertTrue(result['messages'][0]['attachments'][0]['omitted'])
        self.assertEqual(len(FakeImap.mailbox), 4)

    def test_move_and_delete_and_fallback_without_uidplus(self):
        result = self.receive(postAction='move', moveToMailbox='Archive/Größe', maxMessages=1)
        self.assertEqual(result['messages'][0]['postAction'], 'moved')
        self.assertEqual(FakeImap.moved, [(1, '"Archive/Gr&APYA3w-e"')])
        result = self.receive(postAction='delete', maxMessages=1)
        self.assertEqual((result['messages'][0]['uid'], result['messages'][0]['postAction']), ('3', 'deleted'))
        self.assertNotIn(3, FakeImap.mailbox)
        FakeImap.capabilities_list = ('IMAP4REV1',)
        result = self.receive(postAction='delete', maxMessages=1)
        self.assertEqual(result['messages'][0]['postAction'], 'flagged_deleted')
        self.assertIn(4, FakeImap.mailbox)

    def test_search_filters_and_unicode_literal(self):
        self.receive(fromFilter='alice@example.test', subjectFilter='Grüße', since='2026-11-30', unseenOnly=False)
        search = next(command for command in FakeImap.instances[-1].commands if command[0] == 'SEARCH')
        self.assertEqual(search, ('SEARCH', 'CHARSET', 'UTF-8', 'SINCE', '30-Nov-2026', 'FROM', '"alice@example.test"', 'SUBJECT',
                                  'Grüße'.encode()))

    def test_faults(self):
        self.assertFault(lambda: self.receive(subjectFilter='a"\r\nX'), 'VALIDATION', 'HEADER_INJECTION')
        self.assertFault(lambda: self.receive(postAction='move'), 'VALIDATION', 'MOVE_TARGET')
        self.assertFault(lambda: self.receive(since='yesterday'), 'VALIDATION', 'INVALID_DATE')
        self.assertFault(lambda: self.receive(fromFilter='Zoë', subjectFilter='Grüße'), 'VALIDATION', 'SEARCH_CHARSET')
        FakeImap.password = 'other'
        try:
            self.assertFault(self.receive, 'EMAIL_AUTHENTICATION', 'LOGIN')
        finally:
            FakeImap.password = PASSWORD
        FakeImap.fail = {'select': True}
        self.assertFault(self.receive, 'EMAIL_RECEIVE', 'MAILBOX')
        FakeImap.fail = {'store': True}
        self.assertFault(self.receive, 'EMAIL_RECEIVE', 'STORE')

    def test_connection_refused_and_runtime_catch(self):
        self.patch.stop()
        settings = {'host': '127.0.0.1', 'port': closed_port(), 'timeoutSeconds': 5}
        self.assertFault(lambda: email_connectors.execute('email_receive', {}, None, 'imap', settings), 'EMAIL_RECEIVE', 'CONNECTION')
        self.patch.start()
        resource = SharedResource(id='imap1', type='imap', name='IMAP', config={'host': 'imap.example.test', 'username': 'u', 'password': 'wrong'})
        self.assertCaught(flow(basic('email_receive', resourceId='imap1'), 'EMAIL_RECEIVE', 'EMAIL_AUTHENTICATION'),
                          'EMAIL_AUTHENTICATION', [resource], 'LOGIN')
        resource.config['password'] = PASSWORD
        result = run_flow(flow(basic('email_receive', resourceId='imap1', maxMessages=1)), [resource])
        self.assertEqual(result.output['messages'][0]['subject'], 'Grüße')


# -------------------------------------------------------------------- parse

class EmailParseTests(RuntimeAssertions):
    def test_parse_text_base64_nested_and_limits(self):
        raw = eml(9, 'Résumé ✓', attachment=b'A' * 300)
        text_result = email_connectors.execute('email_parse', {}, raw.decode())
        base64_result = email_connectors.execute('email_parse', {'contentBase64': base64.b64encode(raw).decode()}, None)
        self.assertEqual(text_result, base64_result)
        self.assertEqual((text_result['subject'], text_result['messageId'], text_result['attachmentCount']),
                         ('Résumé ✓', '<m9@example.test>', 1))
        self.assertEqual(text_result['headers']['Subject'], 'Résumé ✓')
        limited = email_connectors.execute('email_parse', {'maxAttachmentBytes': 100}, raw)
        self.assertEqual((limited['attachments'][0]['omitted'], limited['attachments'][0]['reason']), (True, 'size limit'))
        from email.message import EmailMessage
        outer = EmailMessage()
        outer['From'], outer['Subject'] = 'a@example.test', 'Fwd'
        outer.set_content('see attached')
        outer.add_attachment(message_from_bytes(raw, policy=policy.default))
        forwarded = email_connectors.execute('email_parse', {}, outer.as_bytes())
        self.assertEqual(forwarded['attachments'][0]['contentType'], 'message/rfc822')
        self.assertIn(b'Message-ID: <m9@example.test>', base64.b64decode(forwarded['attachments'][0]['contentBase64']))
        minimal = email_connectors.execute('email_parse', {}, 'Subject: only\r\n\r\n')
        self.assertEqual((minimal['from'], minimal['to'], minimal['text'], minimal['attachments']), (None, [], '', []))

    def test_parse_faults_and_runtime_catch(self):
        for cfg, payload, code in (({}, '', 'EMPTY_MESSAGE'), ({}, 'just text without headers', 'NOT_A_MESSAGE'),
                                   ({'contentBase64': '@@@'}, None, 'INVALID_BASE64'), ({}, {'a': 1}, 'MISSING_MESSAGE'),
                                   ({'maxMessageBytes': 10}, 'Subject: x\r\n\r\nlong body', 'MESSAGE_TOO_LARGE')):
            with self.subTest(code=code):
                self.assertFault(lambda: email_connectors.execute('email_parse', cfg, payload), 'VALIDATION', code)
        self.assertCaught(flow(basic('email_parse', contentBase64='@@@'), 'VALIDATION'), 'VALIDATION', code='INVALID_BASE64')
        result = run_flow(flow(basic('email_parse', inputMappings={'payload': '"Subject: Runtime\\r\\n\\r\\nok"'})))
        self.assertEqual(result.output['subject'], 'Runtime', result.logs)


# ------------------------------------------------------------------ GraphQL

class GraphQLTests(RuntimeAssertions):
    def test_query_variables_operation_name_and_transport_headers(self):
        with GraphQLServer() as server:
            result = graphql_execute('graphql_invoke', {'url': server.url, 'query': 'query GetOrder($id: ID!) { order(id: $id) { id } }',
                                                        'variables': '{"id": "ü-1"}', 'operationName': 'GetOrder',
                                                        'headers': {'X-Tenant': 't1', 'Content-Type': 'text/plain'}})
        self.assertEqual(result['data'], {'echo': {'id': 'ü-1'}, 'operation': 'GetOrder', 'greeting': 'héllo ✓'})
        self.assertEqual((result['errors'], result['hasErrors'], result['extensions'], result['statusCode']), ([], False, {'cost': 3}, 200))
        sent = GraphQLHandler.requests[-1]
        self.assertEqual(sent['body'], {'query': 'query GetOrder($id: ID!) { order(id: $id) { id } }', 'variables': {'id': 'ü-1'},
                                        'operationName': 'GetOrder'})
        self.assertEqual(sent['headers']['content-type'], 'application/json')
        self.assertIn('application/graphql-response+json', sent['headers']['accept'])
        self.assertEqual(sent['headers']['x-tenant'], 't1')
        self.assertNotIn('?', sent['path'])

    def test_shared_http_connection_base_url_and_basic_auth(self):
        with GraphQLServer() as server:
            base = server.url.rsplit('/', 1)[0]
            connection = {'connectorMode': 'client', 'baseUrl': base, 'authentication': 'Basic', 'username': 'api', 'password': PASSWORD}
            result = graphql_execute('graphql_invoke', {'url': '/graphql', 'query': '{ ok }'}, 'http', connection)
        self.assertEqual(result['statusCode'], 200)
        self.assertEqual(GraphQLHandler.requests[-1]['path'], '/graphql')
        self.assertEqual(GraphQLHandler.requests[-1]['headers']['authorization'], 'Basic ' + base64.b64encode(f'api:{PASSWORD}'.encode()).decode())

    def test_graphql_errors_partial_data_and_http_faults(self):
        with GraphQLServer() as server:
            error = self.assertFault(lambda: graphql_execute('graphql_invoke', {'url': server.url, 'query': '{ invalid }'}),
                                     'GRAPHQL_ERROR', 'GRAPHQL_VALIDATION_FAILED')
            self.assertEqual((error.details['errorCount'], error.details['data']), (2, None))
            self.assertIn('(+1 more)', str(error))
            self.assertFault(lambda: graphql_execute('graphql_invoke', {'url': server.url, 'query': '{ partial }'}), 'GRAPHQL_ERROR', 'FORBIDDEN')
            partial = graphql_execute('graphql_invoke', {'url': server.url, 'query': '{ partial }', 'allowPartialData': True})
            self.assertEqual((partial['data']['order'], partial['hasErrors'], partial['errors'][0]['path']), ({'id': '1'}, True, ['customer']))
            # Partial data never hides a response without data.
            self.assertFault(lambda: graphql_execute('graphql_invoke', {'url': server.url, 'query': '{ invalid }', 'allowPartialData': 'true'}), 'GRAPHQL_ERROR')
            self.assertFault(lambda: graphql_execute('graphql_invoke', {'url': server.url, 'query': '{ notGraphQL }'}), 'GRAPHQL_ERROR', 'INVALID_RESPONSE')
            with self.assertRaises(Exception) as raised:
                graphql_execute('graphql_invoke', {'url': server.url, 'query': '{ serverFault }', 'retryCount': 0})
            self.assertEqual(raised.exception.fault_type, 'HTTP_SERVER_ERROR')
        with self.assertRaises(Exception) as raised:
            graphql_execute('graphql_invoke', {'url': f'http://127.0.0.1:{closed_port()}/graphql', 'query': '{ a }', 'connectionTimeoutMs': 2000})
        self.assertEqual(raised.exception.fault_type, 'HTTP_CONNECTIVITY')
        for cfg, code in (({}, 'MISSING_QUERY'), ({'query': '{a}', 'variables': '[1]'}, 'INVALID_VARIABLES'),
                          ({'query': '{a}', 'variables': '{bad'}, 'INVALID_VARIABLES'), ({'query': '{a}', 'operationName': 'a b'}, 'INVALID_OPERATION_NAME')):
            with self.subTest(code=code):
                self.assertFault(lambda: graphql_execute('graphql_invoke', {'url': 'http://127.0.0.1:1/', **cfg}), 'VALIDATION', code)
        self.assertFault(lambda: graphql_execute('graphql_invoke', {'query': '{a}'}, 'smtp', {'host': 'x'}), 'VALIDATION', 'CONNECTION_TYPE')
        self.assertFault(lambda: graphql_execute('graphql_invoke', {'url': 'http://127.0.0.1:1/', 'query': '{a}', 'headers': {'X-A': 'v\r\nInjected: 1'}}),
                         'HTTP_CONFIGURATION')

    def test_runtime_typed_catch_and_mapped_variables(self):
        with GraphQLServer() as server:
            output = self.assertCaught(flow(basic('graphql_invoke', url=server.url, query='{ partial }'), 'HTTP_SERVER_ERROR', 'GRAPHQL_ERROR'),
                                       'GRAPHQL_ERROR', code='FORBIDDEN')
            self.assertEqual(output['details']['errors'][0]['message'], 'Customer not authorized')
            result = run_flow(flow(basic('graphql_invoke', url=server.url, query='query Q { echo }',
                                         inputMappings={'variables': {'id': '"42"', 'name': '"Zoë"'}})))
            self.assertEqual(result.status, 'completed', result.logs)
            self.assertEqual(result.output['data']['echo'], {'id': '42', 'name': 'Zoë'})


# --------------------------------------------------------------------- LDAP

class LdapTests(RuntimeAssertions):
    def setUp(self):
        self.server = ldap3.Server('directory.test', get_info=ldap3.NONE)
        seed = ldap3.Connection(self.server, user='cn=admin,dc=example,dc=com', password=PASSWORD, client_strategy=ldap3.MOCK_SYNC)
        seed.strategy.add_entry('cn=admin,dc=example,dc=com', {'objectClass': ['person'], 'sn': 'admin', 'userPassword': PASSWORD})
        seed.strategy.add_entry('ou=People,dc=example,dc=com', {'objectClass': ['organizationalUnit'], 'ou': 'People'})
        for index in range(25):
            seed.strategy.add_entry(f'uid=user{index},ou=People,dc=example,dc=com', {
                'objectClass': ['inetOrgPerson'], 'uid': f'user{index}', 'cn': f'Üser {index}', 'sn': 'Test',
                'mail': f'user{index}@example.test', 'jpegPhoto': bytes([index, 255])})
        seed.strategy.add_entry('uid=star*,ou=People,dc=example,dc=com', {'objectClass': ['inetOrgPerson'], 'uid': 'star*', 'cn': 'Star', 'sn': 'S'})
        patches = [patch.object(directory_connectors, '_STRATEGY', ldap3.MOCK_SYNC),
                   patch.object(directory_connectors, '_server', lambda settings: self.server)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.settings = ldap_resource().config

    def run_ldap(self, operation, settings=None, **cfg):
        return directory_connectors.execute(operation, cfg, 'ldap', settings or self.settings)

    def test_search_attributes_binary_scope_and_paging(self):
        result = self.run_ldap('ldap_search', baseDn='ou=People,dc=example,dc=com', filter='(uid={account})',
                               filterParameters={'account': 'user7'}, attributes='uid, cn, jpegPhoto')
        self.assertEqual(result['count'], 1)
        entry = result['entries'][0]
        self.assertEqual(entry['dn'], 'uid=user7,ou=People,dc=example,dc=com')
        self.assertEqual((entry['attributes']['cn'], entry['attributes']['uid']), (['Üser 7'], ['user7']))
        self.assertEqual(base64.b64decode(entry['attributes']['jpegPhoto'][0]), bytes([7, 255]))
        paged = self.run_ldap('ldap_search', filter='(objectClass=inetOrgPerson)', pageSize=10, attributes=['uid'])
        self.assertEqual((paged['count'], paged['truncated'], paged['baseDn']), (26, False, 'dc=example,dc=com'))
        self.assertGreaterEqual(paged['pages'], 3)
        capped = self.run_ldap('ldap_search', filter='(objectClass=inetOrgPerson)', sizeLimit=5, attributes='uid')
        self.assertEqual((capped['count'], capped['truncated']), (5, True))
        base = self.run_ldap('ldap_search', baseDn='ou=People,dc=example,dc=com', scope='base')
        self.assertEqual([item['dn'] for item in base['entries']], ['ou=People,dc=example,dc=com'])
        empty = self.run_ldap('ldap_search', filter='(uid=nobody)')
        self.assertEqual((empty['entries'], empty['count'], empty['truncated']), ([], 0, False))

    def test_filter_values_are_escaped(self):
        injected = self.run_ldap('ldap_search', filter='(uid={account})', filterParameters={'account': '*)(uid=*'})
        self.assertEqual(injected['count'], 0)
        self.assertEqual(injected['filter'], r'(uid=\2a\29\28uid=\2a)')
        star = self.run_ldap('ldap_search', filter='(uid={account})', filterParameters={'account': 'star*'})
        self.assertEqual([item['dn'] for item in star['entries']], ['uid=star*,ou=People,dc=example,dc=com'])

    def test_add_modify_delete(self):
        dn = 'uid=new,ou=People,dc=example,dc=com'
        added = self.run_ldap('ldap_modify', changeType='add', dn=dn, attributes={
            'objectClass': ['inetOrgPerson'], 'uid': 'new', 'cn': 'Nëw', 'sn': 'User', 'jpegPhoto': {'base64': 'AAE='}})
        self.assertEqual((added['success'], added['resultCode'], added['changeType']), (True, 0, 'add'))
        self.run_ldap('ldap_modify', dn=dn, changes=[{'attribute': 'mail', 'action': 'add', 'values': ['a@example.test', 'b@example.test']},
                                                     {'attribute': 'cn', 'action': 'replace', 'values': 'Renamed'}])
        self.run_ldap('ldap_modify', dn=dn, changes={'attribute': 'mail', 'action': 'delete', 'values': ['a@example.test']})
        entry = self.run_ldap('ldap_search', baseDn=dn, scope='base', attributes='mail,cn,jpegPhoto')['entries'][0]['attributes']
        self.assertEqual((entry['mail'], entry['cn'], entry['jpegPhoto']), (['b@example.test'], ['Renamed'], ['AAE=']))
        self.assertTrue(self.run_ldap('ldap_modify', changeType='delete', dn=dn)['success'])
        self.assertEqual(self.run_ldap('ldap_search', filter='(uid=new)')['count'], 0)

    def test_faults(self):
        self.assertFault(lambda: self.run_ldap('ldap_search', settings={**self.settings, 'bindPassword': 'wrong'}),
                         'LDAP_AUTHENTICATION', 'invalidCredentials')
        error = self.assertFault(lambda: self.run_ldap('ldap_search', baseDn='ou=Missing,dc=example,dc=com', scope='base'), 'LDAP_ERROR', 'noSuchObject')
        self.assertEqual(error.details['resultCode'], 32)
        self.assertFault(lambda: self.run_ldap('ldap_modify', changeType='add', dn='uid=user1,ou=People,dc=example,dc=com',
                                               attributes={'objectClass': 'inetOrgPerson', 'uid': 'user1', 'sn': 'x', 'cn': 'x'}),
                         'LDAP_ERROR', 'entryAlreadyExists')
        self.assertFault(lambda: self.run_ldap('ldap_modify', changeType='delete', dn='uid=ghost,ou=People,dc=example,dc=com'), 'LDAP_ERROR', 'noSuchObject')
        for operation, cfg, code in (('ldap_search', {'filter': '(uid={missing})'}, 'MISSING_FILTER_PARAMETER'),
                                     ('ldap_search', {'filter': 'uid=x'}, 'INVALID_FILTER'),
                                     ('ldap_search', {'filter': '(uid=x)\n(cn=y)'}, 'INVALID_FILTER'),
                                     ('ldap_search', {'attributes': 'mail,(bad)'}, 'INVALID_ATTRIBUTE'),
                                     ('ldap_search', {'scope': 'everything'}, 'INVALID_SCOPE'),
                                     ('ldap_search', {'baseDn': 'not a dn'}, 'INVALID_DN'),
                                     ('ldap_modify', {'dn': 'uid=x,dc=example,dc=com', 'changeType': 'add', 'attributes': {'uid': 'x'}}, 'MISSING_OBJECT_CLASS'),
                                     ('ldap_modify', {'dn': 'uid=x,dc=example,dc=com', 'changes': []}, 'MISSING_CHANGES'),
                                     ('ldap_modify', {'dn': 'uid=x,dc=example,dc=com', 'changes': [{'attribute': 'mail', 'action': 'rename'}]}, 'INVALID_CHANGE'),
                                     ('ldap_modify', {'dn': '', 'changeType': 'delete'}, 'MISSING_DN')):
            with self.subTest(code=code):
                self.assertFault(lambda: self.run_ldap(operation, **cfg), 'VALIDATION', code)
        self.assertFault(lambda: self.run_ldap('ldap_search', settings={**self.settings, 'url': 'ldap://directory.test', 'startTls': 'false'}),
                         'VALIDATION', 'PLAINTEXT_LDAP')
        self.assertFault(lambda: self.run_ldap('ldap_search', settings={**self.settings, 'url': 'http://directory.test'}), 'VALIDATION', 'CONNECTION_URL')
        self.assertFault(lambda: directory_connectors.execute('ldap_search', {}, 'smtp', self.settings), 'VALIDATION', 'CONNECTION_TYPE')

    def test_real_strategy_verifies_tls_and_reports_unreachable_directory(self):
        patch.stopall()
        settings = ldap_resource(url=f'ldaps://127.0.0.1:{closed_port()}', timeoutSeconds=3).config
        server = directory_connectors._server(directory_connectors._settings('ldap', settings, {}))
        self.assertEqual((server.ssl, server.tls.validate), (True, ssl.CERT_REQUIRED))
        self.assertFault(lambda: directory_connectors.execute('ldap_search', {}, 'ldap', settings), 'LDAP_ERROR', 'CONNECTION')

    def test_runtime_typed_catch(self):
        resource = ldap_resource(bindPassword='wrong')
        self.assertCaught(flow(basic('ldap_search', resourceId='ldap1'), 'LDAP_ERROR', 'LDAP_AUTHENTICATION'),
                          'LDAP_AUTHENTICATION', [resource], 'invalidCredentials')
        output = self.assertCaught(flow(basic('ldap_modify', resourceId='ldap1', changeType='delete', dn='uid=ghost,dc=example,dc=com'), 'LDAP_ERROR'),
                                   'LDAP_ERROR', [ldap_resource()], 'noSuchObject')
        self.assertEqual(output['details']['resultCode'], 32)
        result = run_flow(flow(basic('ldap_search', resourceId='ldap1', filter='(uid={u})', attributes='mail',
                                     inputMappings={'filterParameters': {'u': '"user3"'}})), [ldap_resource()])
        self.assertEqual(result.output['entries'][0]['attributes']['mail'], ['user3@example.test'], result.logs)


# -------------------------------------------------------------------- Excel

class ExcelWriteTests(RuntimeAssertions):
    def test_round_trip_types_formula_safety_and_precision(self):
        records = [{'id': 1, 'name': 'Zoë ✓', 'amount': Decimal('12.50'), 'big': Decimal('12345678901234567.89'),
                    'active': True, 'when': '2026-01-31', 'at': '2026-01-31T10:15:00Z', 'formula': '=1+1',
                    'plus': '+44 20', 'minus': '-cmd', 'at_sign': '@SUM(A1)', 'customer': {'city': 'Köln', 'zip': '01234'},
                    'tags': ['a', 'b'], 'empty': None},
                   {'id': 2, 'name': '', 'amount': 3.25, 'active': False}]
        path = Path(TEMP.name) / 'round-trip.xlsx'
        result = write_excel({'outputMode': 'file', 'filePath': str(path), 'sheetName': 'Orders ✓'}, records)
        self.assertEqual((result['fileName'], result['sheets'][0]['rowCount'], result['sheets'][0]['name']), ('round-trip.xlsx', 2, 'Orders ✓'))
        read = read_excel({'filePath': str(path)})['workbook']['sheets'][0]
        first, second = read['rows']
        self.assertEqual((first['id'], first['name'], first['amount'], first['active']), (1, 'Zoë ✓', 12.5, True))
        self.assertEqual(first['big'], '12345678901234567.89')
        self.assertEqual((first['formula'], first['plus'], first['minus'], first['at_sign']), ('=1+1', '+44 20', '-cmd', '@SUM(A1)'))
        self.assertEqual(first['customer'], {'city': 'Köln', 'zip': '01234'})
        self.assertEqual(first['tags'], '["a","b"]')
        self.assertTrue(str(first['when']).startswith('2026-01-31'))
        self.assertTrue(str(first['at']).startswith('2026-01-31'))
        self.assertEqual((second['active'], second['amount']), (False, 3.25))
        from openpyxl import load_workbook
        sheet = load_workbook(path)['Orders ✓']
        cells = {sheet.cell(1, column).value: sheet.cell(2, column) for column in range(1, sheet.max_column + 1)}
        for key in ('formula', 'plus', 'minus', 'at_sign'):
            self.assertEqual(cells[key].data_type, 's', key)
            self.assertTrue(cells[key].quotePrefix, key)
        self.assertIsInstance(cells['when'].value, dt.datetime)
        self.assertEqual(cells['at'].value, dt.datetime(2026, 1, 31, 10, 15))
        self.assertEqual(cells['big'].number_format, '@')

    def test_multiple_sheets_column_order_no_header_base64_and_empty(self):
        result = write_excel({'includeHeader': False, 'sheets': [
            {'name': 'A', 'records': [{'x': 1, 'y': 2, 'z': 3}], 'columns': ['z', 'x']},
            {'name': 'Empty', 'records': []}]})
        data = base64.b64decode(result['contentBase64'])
        self.assertEqual(result['sizeBytes'], len(data))
        path = Path(TEMP.name) / 'multi.xlsx'
        path.write_bytes(data)
        from openpyxl import load_workbook
        book = load_workbook(path)
        self.assertEqual(book.sheetnames, ['A', 'Empty'])
        self.assertEqual([[cell.value for cell in row] for row in book['A'].iter_rows()], [[3, 1]])
        self.assertEqual(result['sheets'][1], {'name': 'Empty', 'rowCount': 0, 'columnCount': 0, 'headers': []})

    def test_large_workbook(self):
        records = [{'id': index, 'text': f'row {index} ✓', 'value': index / 3} for index in range(20000)]
        result = write_excel({}, records)
        path = Path(TEMP.name) / 'large.xlsx'
        path.write_bytes(base64.b64decode(result['contentBase64']))
        rows = read_excel({'filePath': str(path)})['workbook']['sheets'][0]['rows']
        self.assertEqual((len(rows), rows[-1]['id'], rows[-1]['text']), (20000, 19999, 'row 19999 ✓'))

    def test_faults_through_runtime(self):
        existing = Path(TEMP.name) / 'exists.xlsx'
        existing.write_bytes(b'keep')
        cases = [({'outputMode': 'file', 'filePath': str(existing)}, [{'a': 1}]),
                 ({'outputMode': 'file', 'filePath': str(Path(TEMP.name) / 'x.csv')}, [{'a': 1}]),
                 ({'sheetName': 'bad/name'}, [{'a': 1}]),
                 ({}, [{'a': float('nan')}]),
                 ({}, ['not an object']),
                 ({'sheets': [{'name': 'S'}, {'name': 's'}]}, None),
                 ({'maxOutputBytes': 10}, [{'a': 1}]),
                 ({}, [{'a': 'bad\x01control'}])]
        for cfg, records in cases:
            with self.subTest(cfg=cfg):
                activity = Activity(id='act', type='excel', name='Write', config={'operation': 'write', **cfg,
                                                                                    **({'records': records} if records is not None else {})})
                self.assertCaught(flow(activity, 'EXCEL_WRITE'), 'EXCEL_WRITE')
        self.assertEqual(existing.read_bytes(), b'keep')
        result = run_flow(flow(Activity(id='act', type='excel', name='Write', config={
            'operation': 'write', 'inputMappings': {'records': '[{"n": 1}, {"n": 2}]'}})))
        self.assertEqual(result.output['sheets'][0]['rowCount'], 2, result.logs)


# ---------------------------------------------------------- exported engine

class ExportedEngineTests(unittest.TestCase):
    def run_export(self, tasks, resources=(), operations=()):
        from app.raw_python import engine_python_files
        project = {'id': 'exp', 'name': 'Export', 'tasks': tasks, 'resources': list(resources), 'properties': {'local': []}}
        files = engine_python_files(project, {'local': []})
        names = set(files)
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            run = subprocess.run([sys.executable, '-B', '-m', 'application.main', '--task', 'main', '--input', '{}'],
                                 cwd=directory, capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        return json.loads(run.stdout), names

    @staticmethod
    def task(activity, catch=None):
        activities = [{'id': 'start', 'name': 'Start', 'type': 'start'}, activity,
                      {'id': 'end', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {'result': '${last}'}}}]
        transitions = [{'id': 'a', 'source': 'start', 'target': activity['id']}, {'id': 'b', 'source': activity['id'], 'target': 'end'}]
        if catch:
            activities += [{'id': 'catch', 'name': 'Catch', 'type': 'catch', 'config': {'catchAll': False, 'errorType': catch}},
                           {'id': 'handled', 'name': 'Handled', 'type': 'end', 'config': {'inputMappings': {
                               'type': '${catch.type}', 'code': '${catch.code}'}}}]
            transitions.append({'id': 'h', 'source': 'catch', 'target': 'handled'})
        return [{'id': 'main', 'name': 'main', 'kind': 'starter', 'activities': activities, 'transitions': transitions}]

    def module_names(self, names):
        return {name for name in names if name.rsplit('/', 1)[-1] in ('email_connectors.py', 'graphql_connector.py', 'directory_connectors.py')}

    def test_exported_engine_runs_email_parse_and_excel_write_only_linking_needed_modules(self):
        raw = 'Subject: Exported ✓\r\nFrom: a@example.test\r\n\r\nbody'
        output, names = self.run_export(self.task({'id': 'act', 'name': 'Parse', 'type': 'basic', 'config': {
            'operation': 'email_parse', 'contentBase64': base64.b64encode(raw.encode()).decode()}}))
        self.assertEqual(output['subject'], 'Exported ✓')
        self.assertEqual({name.rsplit('/', 1)[-1] for name in self.module_names(names)}, {'email_connectors.py'})
        output, names = self.run_export(self.task({'id': 'act', 'name': 'Write', 'type': 'excel', 'config': {
            'operation': 'write', 'records': [{'a': '=cmd', 'b': 2}]}}))
        self.assertEqual(output['sheets'][0]['headers'], ['a', 'b'])
        self.assertEqual(self.module_names(names), set())
        output, _ = self.run_export(self.task({'id': 'act', 'name': 'Write', 'type': 'excel', 'config': {
            'operation': 'write', 'sheetName': 'a:b', 'records': [{'a': 1}]}}, catch='EXCEL_WRITE'))
        self.assertEqual(output['type'], 'EXCEL_WRITE')

    def test_exported_engine_sends_email_and_invokes_graphql(self):
        with SmtpStub('plain') as stub:
            output, names = self.run_export(self.task({'id': 'act', 'name': 'Send', 'type': 'basic', 'config': {
                'operation': 'email_send', 'resourceId': 'smtp1', 'to': 'export@example.test', 'subject': 'From export', 'textBody': 'hi'}}),
                [{'id': 'smtp1', 'type': 'smtp', 'name': 'SMTP', 'config': {'host': '127.0.0.1', 'port': stub.port, 'security': 'none',
                                                                             'fromAddress': 'engine@example.test'}}])
        self.assertEqual(output['accepted'], ['export@example.test'])
        self.assertIn(b'Subject: From export', stub.sessions[-1]['data'])
        with GraphQLServer() as server:
            output, names = self.run_export(self.task({'id': 'act', 'name': 'GraphQL', 'type': 'basic', 'config': {
                'operation': 'graphql_invoke', 'url': server.url, 'query': 'query Q { a }', 'variables': {'n': 1}}}))
            self.assertEqual(output['data']['echo'], {'n': 1})
            self.assertEqual({name.rsplit('/', 1)[-1] for name in self.module_names(names)}, {'graphql_connector.py'})
            output, _ = self.run_export(self.task({'id': 'act', 'name': 'GraphQL', 'type': 'basic', 'config': {
                'operation': 'graphql_invoke', 'url': server.url, 'query': '{ invalid }'}}, catch='GRAPHQL_ERROR'))
            self.assertEqual(output, {'type': 'GRAPHQL_ERROR', 'code': 'GRAPHQL_VALIDATION_FAILED'})

    def test_exported_engine_imap_and_ldap_faults_reach_typed_catch(self):
        output, names = self.run_export(self.task({'id': 'act', 'name': 'Receive', 'type': 'basic', 'config': {
            'operation': 'email_receive', 'resourceId': 'imap1'}}, catch='EMAIL_RECEIVE'),
            [{'id': 'imap1', 'type': 'imap', 'name': 'IMAP', 'config': {'host': '127.0.0.1', 'port': closed_port(), 'timeoutSeconds': 5}}])
        self.assertEqual(output, {'type': 'EMAIL_RECEIVE', 'code': 'CONNECTION'})
        output, names = self.run_export(self.task({'id': 'act', 'name': 'Search', 'type': 'basic', 'config': {
            'operation': 'ldap_search', 'resourceId': 'ldap1'}}, catch='LDAP_ERROR'),
            [{'id': 'ldap1', 'type': 'ldap', 'name': 'LDAP', 'config': {'url': f'ldaps://127.0.0.1:{closed_port()}', 'baseDn': 'dc=example,dc=com',
                                                                         'timeoutSeconds': 3}}])
        self.assertEqual(output, {'type': 'LDAP_ERROR', 'code': 'CONNECTION'})
        self.assertEqual({name.rsplit('/', 1)[-1] for name in self.module_names(names)}, {'directory_connectors.py'})


if __name__ == '__main__':
    unittest.main()
