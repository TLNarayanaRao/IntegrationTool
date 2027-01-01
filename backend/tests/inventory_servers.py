"""Small local servers for the networked activities, and the flows that use them.

Every server answers the same way each time, so Run, Debug, the exported application and the worker can use
them one after the other. Nothing here leaves 127.0.0.1.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import socketserver
import ssl
import tempfile
import threading
from concurrent import futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app.models import SharedResource
from tests.inventory_cases import Flow, b64, basic, ref, step
from tests.test_execution_parity_matrix import act

MAIL = b'From: shop@example.org\r\nTo: a@example.org\r\nSubject: Order 17\r\nContent-Type: text/plain\r\n\r\nHello\r\n'
HL7 = 'MSH|^~\\&|LAB|HOSP|EHR|HOSP|20260301120000||ADT^A01|MSG1|P|2.5\rPID|1||4711\r'
SOAP = '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><{0}>{1}</{0}></soap:Body></soap:Envelope>'


class Tcp(socketserver.ThreadingTCPServer):
    daemon_threads = allow_reuse_address = True

    def handle_error(self, *_):
        pass


class Http(BaseHTTPRequestHandler):
    objects: dict = {}

    def log_message(self, *_):
        pass

    def answer(self, body, kind='application/json', status=200, **headers):
        body = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(status)
        for name, value in {'Content-Type': kind, 'Content-Length': str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def content(self):
        return self.rfile.read(int(self.headers.get('Content-Length') or 0))

    def do_GET(self):
        path = self.path.partition('?')[0]
        if path.startswith('/orders/'):
            self.answer({'id': path.rsplit('/', 1)[1], 'customer': 'Zoë', 'trace': self.headers.get('X-Trace')})
        elif path == '/events':
            self.answer('id: 1\ndata: {"n": 1}\n\nid: 2\ndata: {"n": 2}\n\n', 'text/event-stream')
        elif path == '/odata/Products':
            self.answer({'value': [{'Id': 1, 'Name': 'Zoë'}, {'Id': 2, 'Name': 'B'}]}, **{'OData-Version': '4.0'})
        elif 'list-type=2' in self.path:
            keys = ''.join(f'<Contents><Key>{key}</Key><Size>{len(value)}</Size><ETag>"1"</ETag></Contents>' for key, value in self.objects.items())
            self.answer(f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>{keys}</ListBucketResult>', 'application/xml')
        else:
            self.answer(self.objects.get(path.split('/', 2)[-1], b''), 'application/octet-stream', ETag='"1"')

    def do_PUT(self):
        self.objects[self.path.partition('?')[0].split('/', 2)[-1]] = self.content()
        self.answer(b'', ETag='"1"')

    def do_POST(self):
        body, target = self.content(), (self.headers.get('X-Amz-Target') or '').rpartition('.')[2]
        if target == 'SendMessage':
            self.answer({'MessageId': 'm-1'}, 'application/x-amz-json-1.0')
        elif target == 'ReceiveMessage':
            s3 = {'Records': [{'eventSource': 'aws:s3', 'eventName': 'ObjectCreated:Put', 's3': {'bucket': {'name': 'bucket'}, 'object': {'key': 'in/a.json', 'size': 3}}}]}
            queue = json.loads(body)['QueueUrl']
            self.answer({'Messages': [{'MessageId': 'm-1', 'ReceiptHandle': 'r-1', 'Body': json.dumps(s3) if queue.endswith('files') else '{"id": 1}'}]}, 'application/x-amz-json-1.0')
        elif target:
            self.answer({}, 'application/x-amz-json-1.0')
        elif self.path == '/graphql':
            self.answer({'data': {'order': {'id': json.loads(body)['variables']['id'], 'status': 'OPEN'}}})
        elif self.path == '/soap':
            self.answer(SOAP.format('OrderStatus', 'OPEN' if b'17' in body else 'UNKNOWN'), 'text/xml')
        else:
            self.answer({'received': json.loads(body)}, status=201)


class Imap(socketserver.StreamRequestHandler):
    def handle(self):
        say = lambda *lines: [self.wfile.write(line if isinstance(line, bytes) else line.encode() + b'\r\n') for line in lines]
        say('* OK ready')
        while line := self.rfile.readline():
            tag, _, command = line.decode().strip().partition(' ')
            verb = command.upper()
            if verb.startswith('CAPABILITY'): say('* CAPABILITY IMAP4REV1 UIDPLUS')
            elif verb.startswith(('SELECT', 'EXAMINE')): say('* 1 EXISTS')
            elif verb.startswith('UID SEARCH'): say('* SEARCH 7')
            elif verb.startswith('UID FETCH') and 'RFC822.SIZE' in verb: say(f'* 1 FETCH (UID 7 RFC822.SIZE {len(MAIL)})')
            elif verb.startswith('UID FETCH'): say(f'* 1 FETCH (UID 7 BODY[] {{{len(MAIL)}}}', MAIL, ')')
            elif verb.startswith('LOGOUT'): say('* BYE', f'{tag} OK bye'); return
            say(f'{tag} OK done')


class Ldap(socketserver.BaseRequestHandler):
    """Bind, one person for every search, and success for every change."""

    def handle(self):
        from ldap3.protocol import rfc4511 as p
        from pyasn1.codec.ber import decoder, encoder
        from pyasn1.error import SubstrateUnderrunError
        data = b''

        def reply(message_id, name, operation):
            message = p.LDAPMessage()
            message['messageID'] = p.MessageID(message_id)
            message['protocolOp'] = p.ProtocolOp().setComponentByName(name, operation)
            self.request.sendall(encoder.encode(message))

        def result(kind):
            value = kind()
            value['resultCode'], value['matchedDN'], value['diagnosticMessage'] = 0, '', ''
            return value
        while chunk := self.request.recv(65536):
            data += chunk
            while data:
                try:
                    message, data = decoder.decode(data, asn1Spec=p.LDAPMessage())
                except SubstrateUnderrunError:
                    break
                number, name = int(message['messageID']), message['protocolOp'].getName()
                if name == 'bindRequest':
                    reply(number, 'bindResponse', result(p.BindResponse))
                elif name == 'searchRequest':
                    entry = p.SearchResultEntry()
                    entry['object'] = 'uid=ann,dc=example,dc=org'
                    attribute = p.PartialAttribute()
                    attribute['type'] = 'mail'
                    attribute['vals'] = p.Vals().setComponentByPosition(0, p.AttributeValue('ann@example.org'))
                    entry['attributes'] = p.PartialAttributeList().setComponentByPosition(0, attribute)
                    reply(number, 'searchResEntry', entry)
                    reply(number, 'searchResDone', result(p.SearchResultDone))
                elif name == 'modifyRequest':
                    reply(number, 'modifyResponse', result(p.ModifyResponse))
                else:
                    return


class Mllp(socketserver.StreamRequestHandler):
    def handle(self):
        data = b''
        while chunk := self.request.recv(4096):
            data += chunk
            if data.endswith(b'\x1c\r'):
                control = data.split(b'\r')[0].split(b'|')[9].decode()
                self.request.sendall(f'\x0bMSH|^~\\&|EHR|HOSP|LAB|HOSP|20260301120001||ACK|A1|P|2.5\rMSA|AA|{control}\r\x1c\r'.encode())
                data = b''


def descriptor_set():
    from google.protobuf import descriptor_pb2 as d
    source = d.FileDescriptorProto(name='demo.proto', package='demo', syntax='proto3')
    order = source.message_type.add(name='Order')
    order.field.add(name='name', number=1, type=9, label=1, json_name='name')
    order.field.add(name='number', number=2, type=5, label=1, json_name='number')
    source.service.add(name='Orders').method.add(name='Get', input_type='.demo.Order', output_type='.demo.Order')
    return b64(d.FileDescriptorSet(file=[source]).SerializeToString())


def _grpc_server():
    import grpc
    handler = grpc.method_handlers_generic_handler('demo.Orders', {'Get': grpc.unary_unary_rpc_method_handler(
        lambda request, _context: request, lambda data: data, lambda data: data)})  # answers with the request
    server = grpc.server(futures.ThreadPoolExecutor(2))
    server.add_generic_rpc_handlers((handler,))
    port = server.add_insecure_port('127.0.0.1:0')
    server.start()
    return server, port


class Servers:
    """All servers; ``resources`` and ``flows()`` are ready for a project."""

    def __enter__(self):
        from websockets.sync.server import serve as websocket
        from tests.test_mqtt_connector import FakeBroker
        from tests.test_new_connectivity_activities import SmtpStub
        from tests.test_r25_characters import SmallFtp
        from tests.test_trading_partner import identity
        from tests.test_transfer_network import sftp_server
        self.stack = contextlib.ExitStack()
        stack = self.stack
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        for name in ('ftp', 'sftp', 'aws'):
            (root / name).mkdir()
        authority = identity(root, 'ca', ca=True)
        certificate = identity(root, 'server', issuer=authority, tls_server=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(*certificate)

        def start(server, secure=False):
            if secure:
                server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.server_close)
            stack.callback(server.shutdown)
            return server.server_address[1]
        ThreadingHTTPServer.daemon_threads = True
        Http.objects = {}
        self.http = f'http://127.0.0.1:{start(ThreadingHTTPServer(("127.0.0.1", 0), Http))}'
        ftp = Tcp(('127.0.0.1', 0), SmallFtp)
        ftp.root = root / 'ftp'
        ftp_port = start(ftp)
        sftp = stack.enter_context(sftp_server((root / 'sftp').resolve()))
        sockets = stack.enter_context(websocket(lambda connection: [connection.send(message) for message in connection], '127.0.0.1', 0))
        threading.Thread(target=sockets.serve_forever, daemon=True).start()
        self.ws = f'ws://127.0.0.1:{sockets.socket.getsockname()[1]}/feed'
        smtp = stack.enter_context(SmtpStub())
        imap, ldap = start(Tcp(('127.0.0.1', 0), Imap), True), start(Tcp(('127.0.0.1', 0), Ldap), True)
        self.mllp = start(Tcp(('127.0.0.1', 0), Mllp))
        self.mqtt = FakeBroker()
        stack.callback(self.mqtt.stop)
        grpc_server, self.grpc = _grpc_server()
        stack.callback(lambda: grpc_server.stop(0).wait())
        (root / 'aws/config').write_text('[default]\nregion = us-east-1\n')
        stack.enter_context(patch.dict(os.environ, {
            'AWS_ACCESS_KEY_ID': 'local', 'AWS_SECRET_ACCESS_KEY': 'local', 'AWS_SESSION_TOKEN': '', 'AWS_PROFILE': 'default', 'AWS_DEFAULT_REGION': 'us-east-1',
            'AWS_ENDPOINT_URL_S3': self.http, 'AWS_ENDPOINT_URL_SQS': self.http, 'AWS_IGNORE_CONFIGURED_ENDPOINT_URLS': 'false', 'AWS_EC2_METADATA_DISABLED': 'true',
            'AWS_CONFIG_FILE': str(root / 'aws/config'), 'AWS_SHARED_CREDENTIALS_FILE': str(root / 'aws/none'), 'NO_PROXY': '127.0.0.1'}))
        resource = lambda kind, **config: SharedResource(id=kind, name=kind.upper(), type=kind, config=config)
        self.resources = [
            resource('http', baseUrl=self.http), resource('ftp', host='127.0.0.1', port=ftp_port, username='u', password='p', timeout=5), resource('sftp', **{**sftp, 'timeout': 10}),
            resource('smtp', host='127.0.0.1', port=smtp.port, security='none', fromAddress='shop@example.org'),
            resource('imap', host='127.0.0.1', port=imap, security='ssl', username='u', password='p', caFile=authority[0]),
            resource('ldap', url=f'ldaps://127.0.0.1:{ldap}', bindDn='cn=admin', bindPassword='p', caFile=authority[0])]
        return self

    def __exit__(self, *error):
        return self.stack.__exit__(*error)

    def flows(self):
        config = 'RestInputRequest.Config.'
        descriptor = descriptor_set()
        queue = self.http + '/queue/'
        return [
            Flow('http_calls', [
                step('g', 'http', 'request', {config + 'requestURI': '"/orders/17"', 'RestInputRequest.CustomHeaders': '[{"name": "X-Trace", "value": "t1"}]'}, resourceId='http', method='GET'),
                step('p', 'rest', 'invoke', {config + 'requestURI': '"/orders"', config + 'RequestBody': '{"n": "Zoë"}'}, resourceId='http', method='POST', contentType='application/json'),
                step('e', 'http', 'sse_read', url=self.http + '/events', maxEvents=2), step('w', 'http', 'websocket_exchange', {config + 'RequestBody': '"Zoë"'}, url=self.ws, maxEvents=1),
                step('c', 'http', 'write_precondition', {'RestInputRequest.Headers': '{"if-match": "\\"1\\""}', config + 'currentETag': '"\\"2\\""'}, requireWritePrecondition=True)],
                {'customer': ref('g', 'RestOutputResponse.body.customer'), 'trace': ref('g', 'RestOutputResponse.body.trace'), 'status': ref('p', 'RestOutputResponse.statusLine.statusCode'),
                 'echo': ref('p', 'RestOutputResponse.body.received.n'), 'events': 'count(' + ref('e', 'events') + ')', 'socket': 'count(' + ref('w', 'events') + ')', 'allowed': ref('c', 'allowed'), 'code': ref('c', 'statusCode')},
                {'customer': 'Zoë', 'trace': 't1', 'status': 201, 'echo': 'Zoë', 'events': 2, 'socket': 1, 'allowed': False, 'code': 412}),
            Flow('api_calls', [
                step('s', 'soap', 'request_reply', {'envelope': json.dumps(SOAP.format('GetOrder', '17'))}, url=self.http + '/soap', operationName='GetOrder'),
                basic('o', 'odata_query', url=self.http + '/odata', entitySet='Products'),
                basic('g', 'graphql_invoke', {'variables': '{"id": "17"}'}, url=self.http + '/graphql', query='query($id: ID!) { order(id: $id) { status } }'),
                basic('r', 'grpc_invoke', {'grpcRequest': '{"name": "Zoë", "number": 7}'}, grpcTarget=f'127.0.0.1:{self.grpc}', grpcMethod='demo.Orders/Get', grpcUseTls=False, descriptorSet=descriptor)],
                {'soap': 'contains(string(' + ref('s', 'body') + '), "OPEN")', 'odata': ref('o', 'records.0.Name'), 'graphql': ref('g', 'data.order.status'), 'grpc': ref('r', 'response.name')},
                {'soap': True, 'odata': 'Zoë', 'graphql': 'OPEN', 'grpc': 'Zoë'}),
            *[Flow(f'{kind}_files', [
                step('p', kind, 'put', {'content': '"Zoë 東京"'}, resourceId=kind, remotePath='a.txt', overwrite=True), step('g', kind, 'get', resourceId=kind, remotePath='a.txt'),
                step('l', kind, 'dir', resourceId=kind, remotePath='' if kind == 'ftp' else '/'), step('c', kind, 'change_dir', resourceId=kind, remotePath='/'), step('d', kind, 'delete', resourceId=kind, remotePath='a.txt')],
                {'text': ref('g', 'content'), 'put': ref('p', 'success'), 'deleted': ref('d', 'success')}, {'text': 'Zoë 東京', 'put': True, 'deleted': True}) for kind in ('ftp', 'sftp')],
            Flow('aws', [
                basic('p', 's3_put', {'payload': '"Zoë"'}, bucket='bucket', objectKey='in/a.json'), basic('g', 's3_get', bucket='bucket', objectKey='in/a.json'), basic('l', 's3_list', bucket='bucket'),
                basic('s', 'sqs_send', {'payload': '{"id": 1}'}, queueUrl=queue + 'orders'), basic('a', 'sqs_ack', {'receiptHandle': '"r-1"'}, queueUrl=queue + 'orders')],
                {'content': ref('g', 'contentBase64'), 'key': ref('l', 'objects.0.key'), 'message': ref('s', 'messageId'), 'acknowledged': ref('a', 'acknowledged')},
                {'content': b64('Zoë'), 'key': 'in/a.json', 'message': 'm-1', 'acknowledged': True}),
            Flow('on_sqs', [basic('in', 'sqs_receive', queueUrl=queue + 'orders')], {'body': ref('in', 'body')}, {}),
            Flow('on_s3', [basic('in', 's3_event', queueUrl=queue + 'files')], {'count': 'count(' + ref('in', 'records') + ')'}, {'count': 1}),
            Flow('mail_directory', [
                basic('s', 'email_send', {'to': '["a@example.org"]'}, resourceId='smtp', subject='Order 17', textBody='Hello'), basic('r', 'email_receive', resourceId='imap', mailbox='INBOX', unseenOnly=True, postAction='mark_seen'),
                basic('l', 'ldap_search', {'filterParameters': '{"mail": "ann@example.org"}'}, resourceId='ldap', baseDn='dc=example,dc=org', filter='(mail={mail})'),
                basic('m', 'ldap_modify', {'dn': ref('l', 'entries.0.dn'), 'changes': '[{"attribute": "mail", "action": "replace", "values": ["b@example.org"]}]'}, resourceId='ldap', changeType='modify')],
                {'rejected': 'count(' + ref('s', 'rejected') + ')', 'subject': ref('r', 'messages.0.subject'), 'dn': ref('l', 'entries.0.dn'), 'changed': ref('m', 'success')},
                {'rejected': 0, 'subject': 'Order 17', 'dn': 'uid=ann,dc=example,dc=org', 'changed': True}),
            Flow('mqtt_mllp', [
                basic('p', 'mqtt_publish', {'message': '{"value": 21.5}'}, host='127.0.0.1', port=self.mqtt.port, tls=False, topic='plant/temperature', qos='1', retain=True),
                basic('r', 'mqtt_receive', host='127.0.0.1', port=self.mqtt.port, tls=False, topicFilter='plant/+', maxMessages=1, waitSeconds=5, parseJson=True),
                basic('h', 'mllp_send', {'message': json.dumps(HL7)}, host='127.0.0.1', port=self.mllp, tls=False, timeoutSeconds=5)],
                {'value': ref('r', 'messages.0.payload.value'), 'ack': ref('h', 'ackCode')}, {'value': 21.5, 'ack': 'AA'}),
        ]
