"""HTTP, REST and SOAP behaviour that other products' clients and servers rely on.

Each case failed before: null and boolean text, byte-order marks, declared XML
encodings, SOAP Faults and ?wsdl of a hosted service, MTOM, and TLS settings
that surfaced as plain Python errors.
"""
import asyncio, base64, datetime, socket, tempfile, threading, unittest
from pathlib import Path

import httpx

from app import http_transport as transport
from app.http_messages import soap_fault, soap_multipart, soap_operation, wire_text, xml_encoding
from app.http_server import ListenerApp, listener_config
from test_activity_audit_http import SOAP11, SOAP12, run_activity

ENVELOPE = f'<s:Envelope xmlns:s="{SOAP11}"><s:Body><GetOrder/></s:Body></s:Envelope>'
ALL_BYTES = bytes(range(256)) + b'\r\n\r\r\n\n--X\r\n'


def mtom(envelope=ENVELOPE):
    return (b'--B\r\nContent-Type: application/pdf\r\nContent-Transfer-Encoding: binary\r\nContent-ID: <doc>\r\n'
            b'Content-Disposition: attachment; filename="../order.pdf"\r\n\r\n' + ALL_BYTES +
            b'\r\n--B\r\nContent-Type: application/xop+xml; charset=UTF-8; type="text/xml"\r\nContent-ID: <root>\r\n\r\n'
            + envelope.encode() + b'\r\n--B--\r\n')


MTOM_TYPE = 'multipart/related; type="application/xop+xml"; start="<root>"; boundary=B'


class Server:
    """Raw HTTP/1.1 server: one canned (media, body) per path; None closes the connection first."""

    def __init__(self, replies):
        self.replies, self.seen = replies, []
        self.socket = socket.create_server(('127.0.0.1', 0))
        self.url = f'http://127.0.0.1:{self.socket.getsockname()[1]}'
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                connection, _ = self.socket.accept()
            except OSError:
                return
            with connection, connection.makefile('rb') as stream:
                line = stream.readline().decode('latin1')
                headers = {}
                while (row := stream.readline()) not in (b'\r\n', b''):
                    name, value = row.decode('latin1').split(':', 1)
                    headers[name.lower()] = value.strip()
                body = stream.read(int(headers.get('content-length') or 0))
                if not line:
                    continue
                method, path, _ = line.split(' ', 2)
                self.seen.append((method, path, headers, body))
                queue = self.replies.get(path.split('?')[0], [('application/json', b'{}')])
                reply = queue.pop(0) if len(queue) > 1 else queue[0]
                if reply is not None:
                    connection.sendall(f'HTTP/1.1 200 OK\r\nContent-Type: {reply[0]}\r\nContent-Length: {len(reply[1])}\r\n'
                                       'Connection: close\r\n\r\n'.encode() + reply[1])

    def close(self):
        self.socket.close()


class OutboundTests(unittest.TestCase):
    def serve(self, **replies):
        server = Server({'/' + name: value for name, value in replies.items()})
        self.addCleanup(server.close)
        return server

    def test_null_and_boolean_headers_and_form_fields(self):
        server = self.serve()
        transport.request({'url': server.url + '/a', 'headers': {'X-None': None, 'X-Flag': True, 'X-List': ['a', None, False]}})
        headers = server.seen[-1][2]
        self.assertNotIn('x-none', headers)
        self.assertEqual(headers['x-flag'], 'true')
        self.assertEqual(headers['x-list'], 'false')  # the last of two header lines
        transport.request({'url': server.url + '/a', 'method': 'POST', 'bodyType': 'form',
                           'body': {'flag': False, 'none': None, 'many': [1, True], 'nested': {'a': 1}}})
        self.assertEqual(httpx.QueryParams(server.seen[-1][3].decode()).multi_items(),
                         [('flag', 'false'), ('none', ''), ('many', '1'), ('many', 'true'), ('nested', '{"a": 1}')])
        self.assertEqual([wire_text(value) for value in (None, True, 0, 'x')], ['', 'true', '0', 'x'])

    def test_byte_order_mark_and_declared_xml_encoding(self):
        text = '<?xml version="1.0" encoding="{}"?><n>é</n>'
        server = self.serve(bom=[('application/json', b'\xef\xbb\xbf{"a":1}')],
                            latin=[('text/xml', text.format('ISO-8859-1').encode('latin1'))],
                            utf16=[('application/xml', text.format('UTF-16').encode('utf-16'))],
                            header=[('text/xml; charset=ISO-8859-1', text.format('UTF-8').encode('latin1'))])
        self.assertEqual(transport.request({'url': server.url + '/bom'})['body'], {'a': 1})
        for path in ('/latin', '/utf16', '/header'):
            with self.subTest(path=path):
                self.assertIn('<n>é</n>', transport.request({'url': server.url + path})['body'])
        self.assertIsNone(xml_encoding(b'<?xml version="1.0" encoding="hex"?><a/>', 'text/xml'))
        self.assertIsNone(xml_encoding(b'<?xml version="1.0" encoding="latin1"?><a/>', 'text/plain'))

    def test_a_broken_connection_names_the_server_and_is_not_replayed(self):
        for method in ('GET', 'POST'):
            server = self.serve(a=[None, ('application/json', b'{"ok":true}')])
            config = {'url': server.url + '/a', 'method': method, 'retryCount': 2, 'retryDelayMs': 1}
            with self.subTest(method=method):
                with self.assertRaises(transport.HTTPFault) as raised:
                    transport.request(config)
                self.assertEqual(raised.exception.fault_type, 'HTTP_CONNECTIVITY')
                self.assertIn('127.0.0.1', str(raised.exception))
                self.assertEqual(len(server.seen), 1)

    def test_soap_reply_with_attachments(self):
        server = self.serve(svc=[(MTOM_TYPE, mtom())])
        result = run_activity('soap', {'operation': 'request_reply', 'url': server.url + '/svc', 'envelope': ENVELOPE})
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['body'], ENVELOPE)
        [attachment] = result.output['attachments']
        self.assertEqual((attachment['contentId'], attachment['contentType'], attachment['fileName']), ('doc', 'application/pdf', 'order.pdf'))
        self.assertEqual(base64.b64decode(attachment['binaryContent']), ALL_BYTES)

    def test_soap_fault_inside_a_multipart_reply(self):
        fault = f'<s:Envelope xmlns:s="{SOAP11}"><s:Body><s:Fault><faultcode>s:Client</faultcode><faultstring>No</faultstring></s:Fault></s:Body></s:Envelope>'
        server = self.serve(svc=[(MTOM_TYPE, mtom(fault))])
        result = run_activity('soap', {'operation': 'request_reply', 'url': server.url + '/svc', 'envelope': ENVELOPE})
        self.assertEqual(result.status, 'failed')


class TlsSettingTests(unittest.TestCase):
    def test_unusable_tls_settings_are_configuration_faults(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            key, other = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, 'test')])
            now = datetime.datetime.now(datetime.timezone.utc)
            certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                           .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256()))
            (folder / 'cert.pem').write_bytes(certificate.public_bytes(serialization.Encoding.PEM))

            def write(file, value, encryption):
                (folder / file).write_bytes(value.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption))
            write('key.pem', key, serialization.NoEncryption())
            write('other.pem', other, serialization.NoEncryption())
            write('locked.pem', key, serialization.BestAvailableEncryption(b'right'))
            cert = str(folder / 'cert.pem')
            transport.tls_context({'certificateFile': cert, 'privateKeyFile': str(folder / 'key.pem')}, server=True)
            transport.tls_context({'certificateFile': cert, 'privateKeyFile': str(folder / 'locked.pem'), 'privateKeyPassword': 'right'}, server=True)
            for label, config in {
                    'missing CA': {'certificateAuthorityFile': str(folder / 'none.pem')},
                    'CA without certificate': {'certificateAuthorityFile': str(folder / 'key.pem')},
                    'other key': {'certificateFile': cert, 'privateKeyFile': str(folder / 'other.pem')},
                    'missing key': {'certificateFile': cert, 'privateKeyFile': str(folder / 'none.pem')},
                    'locked key without password': {'certificateFile': cert, 'privateKeyFile': str(folder / 'locked.pem')},
                    'wrong password': {'certificateFile': cert, 'privateKeyFile': str(folder / 'locked.pem'), 'privateKeyPassword': 'top-secret'},
                    'not a store': {'identityStoreFile': cert, 'identityStorePassword': 'top-secret'},
                    'ciphers': {'cipherSuites': 'NOPE'}, 'maximum': {'maximumTlsVersion': 'TLSv1.1'}}.items():
                with self.subTest(label), self.assertRaises(transport.HTTPFault) as raised:
                    transport.tls_context(config)
                self.assertEqual(raised.exception.fault_type, 'HTTP_CONFIGURATION')
                self.assertNotIn('top-secret', str(raised.exception))
            with self.assertRaises(transport.HTTPFault) as raised:
                transport.jwt_token({'jwtAlgorithm': 'RS256', 'jwtPrivateKeyFile': str(folder / 'none.pem')})
            self.assertEqual(raised.exception.fault_type, 'HTTP_CONFIGURATION')


class InboundTests(unittest.TestCase):
    def call(self, activity, method, url, **kwargs):
        cfg = listener_config({}, activity)
        seen = []

        async def handler(metadata, payload):
            seen.append(payload)
            if 'Boom' in str(payload.get('envelope')):
                raise RuntimeError('internal detail')
            return payload['body'] if cfg.get('operation') != 'service' else ENVELOPE

        async def scenario():
            app = ListenerApp([(None, cfg)], handler, cfg, warm_workers=False)
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                    return await client.request(method, url, **kwargs)
            finally:
                app.executor.shutdown(wait=False)
        return asyncio.run(scenario()), seen

    def test_byte_order_mark_and_declared_xml_encoding(self):
        activity = {'operation': 'receiver', 'path': '/x', 'methods': ['POST']}
        response, _ = self.call(activity, 'POST', '/x', content=b'\xef\xbb\xbf{"a":1}', headers={'content-type': 'application/json'})
        self.assertEqual((response.status_code, response.json()), (200, {'a': 1}))
        response, seen = self.call(activity, 'POST', '/x', content='<?xml version="1.0" encoding="ISO-8859-1"?><n>é</n>'.encode('latin1'),
                                   headers={'content-type': 'application/xml'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('<n>é</n>', seen[0]['body'])

    def test_bearer_scheme_is_case_insensitive_but_the_token_is_not(self):
        import jwt
        secret = 's' * 40
        token = jwt.encode({'exp': 9999999999}, secret, algorithm='HS256')
        for connection, value in (({'authentication': 'Bearer', 'bearerToken': 'Tok'}, 'Tok'), ({'authentication': 'JWT', 'jwtSecret': secret}, token)):
            activity = {'operation': 'receiver', 'path': '/x', 'methods': ['GET'], **connection}
            for header, status in ((f'Bearer {value}', 200), (f'bearer {value}', 200), (f'BEARER {value.swapcase()}', 401),
                                   (f'Basic {value}', 401), (value, 401), ('Bearer ', 401)):
                with self.subTest(connection['authentication'], header=header[:8]):
                    self.assertEqual(self.call(activity, 'GET', '/x', headers={'authorization': header})[0].status_code, status)

    def test_soap_failures_are_soap_faults(self):
        service = {'operation': 'service', 'path': '/svc'}
        secured = {**service, 'authentication': 'Basic', 'username': 'u', 'password': 'p'}
        for namespace, media in ((SOAP11, 'text/xml'), (SOAP12, 'application/soap+xml')):
            envelope = ENVELOPE.replace(SOAP11, namespace)
            soap12 = namespace == SOAP12
            for activity, body, status, code in ((service, envelope.replace('GetOrder', 'Boom'), 500, 'env:Receiver' if soap12 else 'soap:Server'),
                                                 (secured, envelope, 401, 'env:Sender' if soap12 else 'soap:Client')):
                with self.subTest(media=media, status=status):
                    response, _ = self.call(activity, 'POST', '/svc', content=body, headers={'content-type': media})
                    self.assertEqual(response.status_code, status)
                    self.assertTrue(response.headers['content-type'].startswith(media))
                    self.assertEqual(soap_fault(response.content)['faultCode'], code)
                    self.assertNotIn('internal detail', response.text)
        response, _ = self.call(service, 'GET', '/svc')
        self.assertEqual((response.status_code, response.headers['allow']), (405, 'OPTIONS, POST'))

    def test_wsdl_is_served_with_the_service_security(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, 'orders.wsdl')
            file.write_bytes('<?xml version="1.0" encoding="ISO-8859-1"?><definitions name="é"/>'.encode('latin1'))
            for source in ({'wsdlContent': '<definitions/>'}, {'wsdl': '<definitions/>'}, {'wsdl': str(file)}):
                service = {'operation': 'service', 'path': '/svc', **source}
                for query in ('?wsdl', '?WSDL', '?wsdl='):
                    response, seen = self.call(service, 'GET', '/svc' + query)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn(b'<definitions', response.content)
                    self.assertTrue(response.headers['content-type'].startswith('text/xml'))
                    self.assertEqual(seen, [])
            self.assertEqual(self.call(service, 'HEAD', '/svc?wsdl')[0].content, b'')
            secured = {**service, 'authentication': 'Basic', 'username': 'u', 'password': 'p'}
            self.assertEqual(self.call(secured, 'GET', '/svc?wsdl')[0].status_code, 401)
            self.assertEqual(self.call(secured, 'GET', '/svc?wsdl', auth=('u', 'p'))[0].status_code, 200)
        self.assertEqual(self.call({'operation': 'service', 'path': '/svc'}, 'GET', '/svc?wsdl')[0].status_code, 404)

    def test_operation_and_attachments_of_a_soap_request(self):
        service = {'operation': 'service', 'path': '/svc'}
        _, [payload] = self.call(service, 'POST', '/svc', content=ENVELOPE, headers={'content-type': 'text/xml'})
        self.assertEqual((payload['operation'], payload['envelope']), ('GetOrder', ENVELOPE))
        response, [payload] = self.call(service, 'POST', '/svc', content=mtom(), headers={'content-type': MTOM_TYPE})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((payload['operation'], payload['envelope']), ('GetOrder', ENVELOPE))
        self.assertEqual(base64.b64decode(payload['attachments'][0]['binaryContent']), ALL_BYTES)
        empty = f'<s:Envelope xmlns:s="{SOAP11}"><s:Body/></s:Envelope>'
        self.assertEqual(soap_operation(empty, {'soapaction': '"urn:Ping"'}), 'urn:Ping')
        self.assertEqual(soap_operation(empty, {'content-type': 'application/soap+xml; action="urn:Ping"'}), 'urn:Ping')
        self.assertIsNone(soap_operation('hello', {}))
        with self.assertRaises(ValueError):
            soap_multipart('multipart/related; boundary=B', b'nothing')

    def test_studio_preview_answers_like_the_hosted_service(self):
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app import main
        from app.models import Project
        project = Project.model_validate({'id': 'soap-preview', 'name': 'Preview', 'tasks': [{'id': 't', 'name': 'T', 'kind': 'starter',
            'activities': [{'id': 'in', 'type': 'soap', 'name': 'In', 'config': {
                'operation': 'service', 'path': '/svc', 'wsdlContent': '<definitions/>', 'authentication': 'Basic', 'username': 'u', 'password': 'p'}}],
            'transitions': []}]})
        seen = []

        async def run(task, payload, *_, **__):
            seen.append(payload)
            return Result()

        class Result:
            status, output, logs, run_id = 'completed', ENVELOPE, [], 'r1'

        async def nothing(*_, **__):
            return None
        with patch.object(main, 'get_project', return_value=project), patch.object(main.runtime, 'run', run), \
                patch.object(main, 'append_project_logs'), patch.object(main, '_publish_runtime_state'), patch.object(main, '_record_execution', nothing):
            client = TestClient(main.app, base_url='http://127.0.0.1:8787')
            url = next(route.path for route in main.app.routes if getattr(route, 'endpoint', None) is main.invoke_listener)
            url = url.replace('{project_id}', 'soap-preview').replace('{listener_path:path}', 'svc')
            self.assertEqual(client.get(url + '?WSDL', auth=('u', 'p')).text, '<definitions/>')
            rejected = client.post(url, content=ENVELOPE, headers={'content-type': 'text/xml'})
            self.assertEqual((rejected.status_code, soap_fault(rejected.content)['faultCode']), (401, 'soap:Client'))
            self.assertIn('Basic', rejected.headers['www-authenticate'])
            answered = client.post(url, content=mtom(), headers={'content-type': MTOM_TYPE}, auth=('u', 'p'))
            self.assertEqual(answered.status_code, 200, answered.text)
        self.assertEqual((seen[0]['operation'], seen[0]['envelope'], len(seen[0]['attachments'])), ('GetOrder', ENVELOPE, 1))


class ExportedEngineTests(unittest.TestCase):
    def test_soap_service_and_request_reply_in_the_exported_application(self):
        import subprocess, sys
        from app.models import Project
        from app.raw_python import engine_python_files
        upstream = Server({'/svc': [(MTOM_TYPE, mtom())]})
        self.addCleanup(upstream.close)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        project = Project.model_validate({'id': 'soap-export', 'name': 'Soap export',
            'resources': [{'id': 'web', 'name': 'Web', 'type': 'http', 'config': {'host': '127.0.0.1', 'port': port}}],
            'tasks': [{'id': 't', 'name': 'T', 'kind': 'starter', 'activities': [
                {'id': 'in', 'type': 'soap', 'name': 'In',
                 'config': {'resourceId': 'web', 'operation': 'service', 'path': '/svc', 'wsdlContent': '<definitions/>'}},
                {'id': 'call', 'type': 'soap', 'name': 'Call', 'config': {
                    'operation': 'request_reply', 'url': upstream.url + '/svc', 'inputMappings': {'envelope': '${input.envelope}'}}},
                {'id': 'out', 'type': 'http_response', 'name': 'Out', 'config': {
                    'statusCode': 200, 'contentType': 'text/xml', 'inputMappings': {'body': '${activities.call.output.body}'}}}],
                'transitions': [{'id': 'a', 'source': 'in', 'target': 'call'}, {'id': 'b', 'source': 'call', 'target': 'out'}]}]})
        with tempfile.TemporaryDirectory() as folder:
            for name, data in engine_python_files(project.model_dump(), {'local': []}).items():
                target = Path(folder, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            driver = Path(folder, 'check.py')
            driver.write_text(f'''import asyncio, httpx
from application.main import run_application
async def check():
    job = asyncio.create_task(run_application('local'))
    url = 'http://127.0.0.1:{port}/svc'
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            for _ in range(40):
                if job.done(): await job
                try: wsdl = await client.get(url + '?wsdl', timeout=1); break
                except (httpx.ConnectError, httpx.TimeoutException): await asyncio.sleep(.05)
            else: raise AssertionError('Listener did not start')
            assert (wsdl.status_code, wsdl.text) == (200, '<definitions/>'), wsdl.text
            answer = await client.post(url, content={ENVELOPE!r}, headers={{'content-type': 'text/xml'}})
            assert (answer.status_code, answer.text) == (200, {ENVELOPE!r}), answer.text
            refused = await client.post(url, content=b'\\xff', headers={{'content-type': 'text/xml; charset=utf-8'}})
            assert refused.status_code == 400 and 'soap:Client' in refused.text, refused.text
    finally:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
asyncio.run(check())
''', encoding='utf-8')
            result = subprocess.run([sys.executable, str(driver)], cwd=folder, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(upstream.seen[-1][3].decode(), ENVELOPE)


if __name__ == '__main__':
    unittest.main()
