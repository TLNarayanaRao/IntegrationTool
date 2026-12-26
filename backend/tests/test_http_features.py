"""API keys, AWS signatures, WS-Security, WSDL contracts, attachments, paging and compression over real sockets."""
import asyncio
import base64
import gzip
import hashlib
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import jwt

from app import soap_contract
from app.http_security import add_ws_security, check_ws_security, sign_aws
from app.http_server import listener_config, serve
from app.http_transport import HTTPFault, request
from test_activity_audit_http import run_activity

SOAP11 = 'http://schemas.xmlsoap.org/soap/envelope/'
SECRET = 'feature-test-secret-value-32-bytes!'
SCHEMA = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:t="urn:orders" targetNamespace="urn:orders" elementFormDefault="qualified">
  <xs:simpleType name="Status"><xs:restriction base="xs:string"><xs:enumeration value="OPEN"/><xs:enumeration value="CLOSED"/></xs:restriction></xs:simpleType>
  <xs:complexType name="Line"><xs:sequence><xs:element name="sku" type="xs:string"/><xs:element name="quantity" type="xs:int"/></xs:sequence></xs:complexType>
  <xs:element name="GetOrder"><xs:complexType><xs:sequence><xs:element name="id" type="xs:int"/><xs:element name="line" type="t:Line" minOccurs="0"/></xs:sequence></xs:complexType></xs:element>
  <xs:element name="GetOrderResponse"><xs:complexType><xs:sequence><xs:element name="status" type="t:Status"/></xs:sequence></xs:complexType></xs:element>
</xs:schema>'''


def wsdl(endpoint='http://localhost/orders', schema=SCHEMA):
    return f'''<wsdl:definitions xmlns:wsdl="http://schemas.xmlsoap.org/wsdl/" xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
 xmlns:soap12="http://schemas.xmlsoap.org/wsdl/soap12/" xmlns:tns="urn:service" xmlns:o="urn:orders" targetNamespace="urn:service">
 <wsdl:types>{schema}</wsdl:types>
 <wsdl:message name="In"><wsdl:part name="p" element="o:GetOrder"/></wsdl:message>
 <wsdl:message name="Out"><wsdl:part name="p" element="o:GetOrderResponse"/></wsdl:message>
 <wsdl:portType name="PT"><wsdl:operation name="GetOrder"><wsdl:documentation>Reads one order.</wsdl:documentation>
  <wsdl:input message="tns:In"/><wsdl:output message="tns:Out"/></wsdl:operation></wsdl:portType>
 <wsdl:binding name="B" type="tns:PT"><soap:binding transport="http://schemas.xmlsoap.org/soap/http"/>
  <wsdl:operation name="GetOrder"><soap:operation soapAction="urn:service/GetOrder"/><wsdl:input><soap:body use="literal"/></wsdl:input><wsdl:output><soap:body use="literal"/></wsdl:output></wsdl:operation></wsdl:binding>
 <wsdl:binding name="B12" type="tns:PT"><soap12:binding transport="http://schemas.xmlsoap.org/soap/http"/>
  <wsdl:operation name="GetOrder"><soap12:operation soapAction="urn:service/GetOrder"/><wsdl:input><soap12:body use="literal"/></wsdl:input><wsdl:output><soap12:body use="literal"/></wsdl:output></wsdl:operation></wsdl:binding>
 <wsdl:service name="Orders"><wsdl:port name="Soap11" binding="tns:B"><soap:address location="{endpoint}"/></wsdl:port>
  <wsdl:port name="Soap12" binding="tns:B12"><soap12:address location="{endpoint}"/></wsdl:port></wsdl:service>
</wsdl:definitions>'''


def envelope(content, header=''):
    return f'<s:Envelope xmlns:s="{SOAP11}">{header}<s:Body>{content}</s:Body></s:Envelope>'


ORDER = '<GetOrder xmlns="urn:orders"><id>7</id></GetOrder>'
REPLY = envelope('<GetOrderResponse xmlns="urn:orders"><status>OPEN</status></GetOrderResponse>')


class Upstream:
    """A server that records requests and answers with ``reply(handler, body)`` -> (status, headers, bytes)."""

    def __init__(self, reply):
        outer = self
        self.seen = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def handle_any(self):
                body = self.rfile.read(int(self.headers.get('content-length') or 0))
                outer.seen.append({'method': self.command, 'path': self.path, 'headers': {k.lower(): v for k, v in self.headers.items()}, 'body': body})
                status, headers, content = reply(self, body)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            do_GET = do_POST = do_PUT = handle_any

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()


def ok(handler, body):
    return 200, {'Content-Type': 'application/json'}, b'{"ok":true}'


def run_soap(config):
    return run_activity('soap', {'operation': 'request_reply', **config})


class Service:
    """The real listener around one handler."""

    def __init__(self, handler, connection=None, activity=None):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        self.url = f'http://127.0.0.1:{port}'
        self.payloads = []
        connection = {'host': '127.0.0.1', 'port': port, 'connectorMode': 'server', **(connection or {})}
        activity = {'path': '/in', 'methods': 'GET,POST', 'operation': 'listen', **(activity or {})}

        async def handle(metadata, payload):
            self.payloads.append(payload)
            return {'statusCode': 200, **handler(payload)}

        async def main():
            self.loop, self.task = asyncio.get_running_loop(), asyncio.create_task(serve([(('t', 'l'), connection, activity)], handle))
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
        self.thread.start()
        for _ in range(200):
            if not self.thread.is_alive():
                break
            try:
                socket.create_connection(('127.0.0.1', port), 0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError('listener did not start')

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.loop.call_soon_threadsafe(self.task.cancel)
        self.thread.join(15)


class ApiKeyTests(unittest.TestCase):
    def test_client_and_server_agree_in_every_location(self):
        for location in ('header', 'query', 'cookie'):
            with self.subTest(location=location):
                auth = {'authentication': 'API Key', 'apiKeyLocation': location, 'apiKeyName': 'X-Key', 'apiKeySecret': SECRET}
                with Service(lambda payload: {'body': {'ok': True}}, auth) as service:
                    result = request({'url': service.url + '/in', 'query': {'a': '1 2'}, 'headers': {'Cookie': 'b=2'}, **auth})
                    self.assertEqual(result['body'], {'ok': True})
                    payload = service.payloads[0]
                    self.assertEqual(payload['query'], {'a': '1 2'})
                    self.assertNotIn(SECRET, json.dumps(payload, default=str), 'the key must not reach the flow')
                    for wrong in ({}, {'params': {'X-Key': 'no'}, 'headers': {'X-Key': 'no', 'Cookie': 'X-Key=no'}}):
                        self.assertEqual(httpx.get(service.url + '/in', **wrong).status_code, 401)

    def test_settings_are_checked(self):
        for bad in ({'apiKeySecret': ''}, {'apiKeyLocation': 'body'}, {'apiKeyName': 'a b'}, {'apiKeyName': 'Host'}, {'apiKeySecret': 'a\r\nb'}):
            with self.subTest(bad=bad), self.assertRaises(HTTPFault) as caught:
                request({'url': 'http://127.0.0.1:9', 'authentication': 'API Key', 'apiKeySecret': 'k', **bad})
            self.assertEqual(caught.exception.fault_type, 'HTTP_CONFIGURATION')


class AwsTests(unittest.TestCase):
    AWS = {'awsAccessKeyId': 'AKIDEXAMPLE', 'awsSecretAccessKey': 'wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY', 'awsRegion': 'us-east-1', 'awsService': 'service'}

    def test_published_signature(self):
        now = datetime(2015, 8, 30, 12, 36, tzinfo=timezone.utc)
        signed = sign_aws(self.AWS, 'GET', 'https://example.amazonaws.com/?Param2=value2&Param1=value1', {'Host': 'example.amazonaws.com'}, hashlib.sha256(b'').hexdigest(), now)
        self.assertTrue(signed['Authorization'].endswith('Signature=b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500'))

    def test_requests_match_botocore(self):
        from botocore.auth import S3SigV4Auth, SigV4Auth
        from botocore.awsrequest import AWSRequest
        from botocore.credentials import Credentials
        with Upstream(ok) as server:
            for service, path, query in (('execute-api', '/stage/a b/ü', {'q': 'x y+z', 'b': ['2', '1']}), ('s3', '/bucket/a b/ü', {'prefix': 'p/q'})):
                with self.subTest(service=service):
                    cfg = {'authentication': 'AWS Signature V4', **self.AWS, 'awsService': service, 'awsSessionToken': 'session'}
                    request({'url': server.url + path, 'method': 'POST', 'body': {'n': 1}, 'bodyType': 'json', 'query': query, **cfg})
                    sent = server.seen[-1]
                    headers = {key: sent['headers'][key] for key in ('host', 'content-type')}
                    other = AWSRequest('POST', server.url + sent['path'], data=sent['body'], headers=headers)
                    signer = (S3SigV4Auth if service == 's3' else SigV4Auth)(Credentials(self.AWS['awsAccessKeyId'], self.AWS['awsSecretAccessKey'], 'session'), service, 'us-east-1')
                    other.context['timestamp'] = sent['headers']['x-amz-date']
                    other.headers['X-Amz-Date'] = sent['headers']['x-amz-date']
                    other.headers['X-Amz-Security-Token'] = 'session'
                    if service == 's3':
                        other.headers['X-Amz-Content-SHA256'] = hashlib.sha256(sent['body']).hexdigest()
                    expected = signer.signature(signer.string_to_sign(other, signer.canonical_request(other)), other)
                    self.assertTrue(sent['headers']['authorization'].endswith('Signature=' + expected), sent['path'])


class OAuthTests(unittest.TestCase):
    def test_password_grant_and_audience(self):
        from app import http_transport
        def reply(handler, body):
            return 200, {'Content-Type': 'application/json'}, json.dumps({'access_token': 'T', 'token_type': 'Bearer', 'expires_in': 60}).encode()
        with Upstream(reply) as server:
            cfg = {'oauthTokenUrl': server.url + '/token', 'oauthGrantType': 'password', 'oauthClientId': 'c', 'oauthClientSecret': 's',
                   'oauthUsername': 'u', 'oauthPassword': 'p&1', 'oauthAudience': 'https://api', 'authentication': 'OAuth2', 'url': server.url + '/x'}
            original = http_transport.secure_url
            http_transport.secure_url = lambda url, cfg: url  # the token endpoint is HTTPS only in production
            try:
                request(cfg)
            finally:
                http_transport.secure_url = original
            sent = dict(urllib.parse.parse_qsl(server.seen[0]['body'].decode()))
            self.assertEqual({key: sent.get(key) for key in ('grant_type', 'username', 'password', 'audience')},
                             {'grant_type': 'password', 'username': 'u', 'password': 'p&1', 'audience': 'https://api'})
            self.assertEqual(server.seen[1]['headers']['authorization'], 'Bearer T')
        with self.assertRaises(HTTPFault):
            request({**cfg, 'oauthPassword': ''})


class ScopeTests(unittest.TestCase):
    def test_required_jwt_scopes(self):
        cfg = {'authentication': 'JWT', 'jwtSecret': SECRET, 'jwtRequiredScopes': 'orders.read orders.write'}
        with Service(lambda payload: {'body': 'ok'}, cfg) as service:
            for claims, status in (({'scope': 'orders.read orders.write x'}, 200), ({'scp': ['orders.write', 'orders.read']}, 200), ({'scope': 'orders.read'}, 403), ({}, 403)):
                with self.subTest(claims=claims):
                    token = jwt.encode({'exp': int(time.time()) + 60, **claims}, SECRET, 'HS256')
                    self.assertEqual(httpx.get(service.url + '/in', headers={'Authorization': 'Bearer ' + token}).status_code, status)


class CompressionTests(unittest.TestCase):
    def test_request_compression_round_trip(self):
        with Service(lambda payload: {'body': payload['body']}) as service:
            body = {'text': 'ä' * 5000}
            result = request({'url': service.url + '/in', 'method': 'POST', 'body': body, 'bodyType': 'json', 'compressRequest': True})
            self.assertEqual(result['body'], body)
            self.assertNotIn('content-encoding', service.payloads[0]['headers'])

    def test_incoming_content_encodings(self):
        import zlib
        with Service(lambda payload: {'body': payload['body']}, activity={'maxRequestBodyBytes': 5000}) as service:
            def post(content, encoding, media='application/json'):
                return httpx.post(service.url + '/in', content=content, headers={'Content-Type': media, 'Content-Encoding': encoding})
            raw = b'{"a":1}'
            self.assertEqual(post(zlib.compress(raw), 'deflate').json(), {'a': 1})
            self.assertEqual(post(gzip.compress(raw[:3]) + gzip.compress(raw[3:]), 'gzip').json(), {'a': 1})
            self.assertEqual(post(raw, 'identity').json(), {'a': 1})
            self.assertEqual(post(raw, 'br').status_code, 415)
            self.assertEqual(post(raw, 'gzip').status_code, 400)
            self.assertEqual(post(gzip.compress(raw)[:-9], 'gzip').status_code, 400)
            self.assertEqual(post(gzip.compress(b'"' + b'a' * 1000000 + b'"'), 'gzip').status_code, 413)
            packed = gzip.compress(raw)
            post(packed, 'gzip', 'application/octet-stream')
            self.assertEqual(base64.b64decode(service.payloads[-1]['binaryContent']), packed, 'binary content keeps its bytes')

    def test_response_compression(self):
        reply = {'body': {'text': 'x' * 5000}, 'headers': {'ETag': '"v1"', 'Vary': 'Origin'}}
        with Service(lambda payload: reply if payload['query'].get('big') else {'body': 'small'}, activity={'compressResponses': True, 'methods': 'GET'}) as service:
            big = httpx.get(service.url + '/in?big=1', headers={'Accept-Encoding': 'gzip'})
            self.assertEqual((big.headers['content-encoding'], big.headers['etag'], big.headers['vary']), ('gzip', 'W/"v1"', 'Origin, Accept-Encoding'))
            self.assertEqual(big.json(), reply['body'])
            self.assertLess(int(big.headers['content-length']), 500)
            for accept in ('identity', 'gzip;q=0', 'br'):
                self.assertNotIn('content-encoding', httpx.get(service.url + '/in?big=1', headers={'Accept-Encoding': accept}).headers)
            self.assertNotIn('content-encoding', httpx.get(service.url + '/in', headers={'Accept-Encoding': 'gzip'}).headers)


class PagingTests(unittest.TestCase):
    ROWS = [{'id': index} for index in range(7)]

    def reply(self, handler, body):
        parts = urllib.parse.urlsplit(handler.path)
        query = dict(urllib.parse.parse_qsl(parts.query))
        headers, size = {'Content-Type': 'application/json'}, 3
        kind = parts.path.strip('/')
        start = {'page': (int(query.get('page', 1)) - 1) * size}.get(kind, int(query.get('offset') or query.get('cursor') or 0))
        rows, following = self.ROWS[start:start + size], start + size if start + size < len(self.ROWS) else None
        value = {'data': {'items': rows}, 'filter': query.get('filter')}
        if kind == 'link':
            if following:
                headers['Link'] = f'</link?filter=a%20b&offset=0>; rel="first", </link?filter=a%20b&offset={following}>; title="a, b"; rel="next"'
            return 200, headers, json.dumps(rows).encode()
        if kind == 'url':
            value['next'] = f'http://{handler.headers["host"]}/url?filter=a+b&offset={following}' if following else None
        if kind == 'cursor':
            value['next'] = following
        if kind == 'elsewhere':
            value['next'] = 'http://other.invalid/steal'
        if kind == 'stuck':
            value = {'data': {'items': self.ROWS[:3]}}
        return 200, headers, json.dumps(value).encode()

    def fetch(self, server, path, mode, **settings):
        return request({'url': server.url + '/' + path, 'method': 'GET', 'query': {'filter': 'a b'}, 'pagination': mode, 'pageItemsPath': 'data.items', **settings})

    def test_every_mode_reads_all_rows(self):
        with Upstream(self.reply) as server:
            for path, mode, settings in (('link', 'link_header', {'pageItemsPath': ''}), ('url', 'next_url', {'pageNextPath': 'next'}), ('cursor', 'cursor', {'pageNextPath': 'next'}),
                                         ('page', 'page', {'pageSize': 3, 'pageSizeParameter': 'limit'}), ('offset', 'offset', {})):
                with self.subTest(mode=mode):
                    server.seen.clear()
                    result = self.fetch(server, path, mode, **settings)
                    self.assertEqual((result['body'], result['itemCount'], result['truncated']), (self.ROWS, 7, False))
                    for seen in server.seen:
                        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(seen['path']).query)['filter'], ['a b'])

    def test_limits_and_protection(self):
        with Upstream(self.reply) as server:
            self.assertEqual([self.fetch(server, 'offset', 'offset', maxPages=2)[key] for key in ('pageCount', 'itemCount', 'truncated')], [2, 6, True])
            self.assertEqual([self.fetch(server, 'offset', 'offset', maxItems=4)[key] for key in ('itemCount', 'truncated')], [4, True])
            self.assertFalse(self.fetch(server, 'offset', 'offset', maxItems=7, pageSize=3)['truncated'])
            for path, mode, settings, kind in (('elsewhere', 'next_url', {'pageNextPath': 'next'}, 'HTTP_SECURITY'), ('stuck', 'page', {}, 'HTTP_BAD_RESPONSE'),
                                               ('page', 'page', {'pageItemsPath': 'data'}, 'HTTP_BAD_RESPONSE'), ('page', 'page', {'method': 'POST'}, 'HTTP_CONFIGURATION'), ('page', 'cursor', {}, 'HTTP_CONFIGURATION')):
                with self.subTest(path=path, mode=mode), self.assertRaises(HTTPFault) as caught:
                    self.fetch(server, path, mode, **settings)
                self.assertEqual(caught.exception.fault_type, kind)

    def test_with_an_api_key_and_a_mapped_request(self):
        with Upstream(self.reply) as server:
            result = request({'baseUrl': server.url, 'pagination': 'next_url', 'pageItemsPath': 'data.items', 'pageNextPath': 'next', 'authentication': 'API Key', 'apiKeyLocation': 'query',
                              'apiKeyName': 'k', 'apiKeySecret': 'v', 'RestInputRequest': {'Config': {'Method': 'GET', 'requestURI': '/url', 'QueryParameters': {'filter': 'a b'}}}})
            self.assertEqual(result['body'], self.ROWS)
            for seen in server.seen:
                self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(seen['path']).query)['k'], ['v'])


class WsSecurityTests(unittest.TestCase):
    CFG = {'wsUsername': 'partner', 'wsPassword': 'pässword'}

    def test_digest_and_text_round_trip(self):
        for mode in ('PasswordText', 'PasswordDigest'):
            with self.subTest(mode=mode), Service(lambda payload: {'body': REPLY}, activity={'operation': 'service', 'methods': 'POST', 'wsSecurity': mode, **self.CFG}) as service:
                result = run_soap({'url': service.url + '/in', 'envelope': envelope(ORDER), 'wsSecurity': mode, **self.CFG})
                self.assertEqual(result.status, 'completed', result.logs)
                payload = service.payloads[0]
                self.assertEqual((payload['auth'], payload['operation']), ({'subject': 'partner'}, 'GetOrder'))
                self.assertNotIn('Password', json.dumps(payload, default=str))
                refused = run_soap({'url': service.url + '/in', 'envelope': envelope(ORDER), 'wsSecurity': mode, 'wsUsername': 'partner', 'wsPassword': 'wrong'})
                self.assertEqual(refused.status, 'failed')
                bare = httpx.post(service.url + '/in', content=envelope(ORDER), headers={'Content-Type': 'text/xml'})
                self.assertEqual(bare.status_code, 403)
                self.assertIn('Fault', bare.text)
                self.assertEqual(len(service.payloads), 1)

    def test_replay_expiry_and_type(self):
        cfg = {**self.CFG, 'wsSecurity': 'PasswordDigest', '_httpScope': 'replay-test'}
        signed = add_ws_security(cfg, envelope(ORDER))
        self.assertEqual(check_ws_security(cfg, signed)[1], 'partner')
        with self.assertRaises(HTTPFault):
            check_ws_security(cfg, signed)
        for moment in (-3600, 3600):
            with self.assertRaises(HTTPFault):
                check_ws_security(cfg, add_ws_security(cfg, envelope(ORDER), datetime.now(timezone.utc) + timedelta(seconds=moment)))
        with self.assertRaises(HTTPFault):  # a plain password is not accepted where a digest is required
            check_ws_security(cfg, add_ws_security({**cfg, 'wsSecurity': 'PasswordText'}, envelope(ORDER)))


class WsdlTests(unittest.TestCase):
    def test_describe(self):
        [first, second] = soap_contract.contract({'wsdlContent': wsdl()}).describe()['operations']
        self.assertEqual([first[key] for key in ('service', 'port', 'name', 'soapVersion', 'soapAction', 'documentation')], ['Orders', 'Soap11', 'GetOrder', '1.1', 'urn:service/GetOrder', 'Reads one order.'])
        self.assertEqual(second['soapVersion'], '1.2')
        contract = soap_contract.contract({'wsdlContent': wsdl()})
        self.assertEqual(contract.errors(first['sampleRequest']), [])
        self.assertEqual(contract.errors(second['sampleResponse'], 'output'), [])

    def test_referenced_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            imports = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:import namespace="urn:orders" schemaLocation="types/orders.xsd"/></xs:schema>'
            (root / 'types').mkdir()
            (root / 'types' / 'orders.xsd').write_text(SCHEMA.replace('<xs:simpleType name="Status">', '<xs:include schemaLocation="line.xsd"/><xs:simpleType name="Status">')
                                                       .replace('<xs:complexType name="Line"><xs:sequence><xs:element name="sku" type="xs:string"/><xs:element name="quantity" type="xs:int"/></xs:sequence></xs:complexType>', ''), encoding='utf-8')
            (root / 'types' / 'line.xsd').write_text('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" elementFormDefault="qualified"><xs:complexType name="Line"><xs:sequence><xs:element name="sku" type="xs:string"/></xs:sequence></xs:complexType></xs:schema>', encoding='utf-8')
            (root / 'orders.wsdl').write_text(wsdl(schema=imports), encoding='utf-8')
            contract = soap_contract.contract({'wsdl': str(root / 'orders.wsdl')})
            sample = contract.describe()['operations'][0]['sampleRequest']
            self.assertIn('sku', sample)
            self.assertEqual(contract.errors(sample), [])
            for location in ('../outside.xsd', 'https://example.com/a.xsd', 'missing.xsd'):
                bad = soap_contract.Contract(wsdl(schema=imports.replace('types/orders.xsd', location)), folder)
                with self.subTest(location=location), self.assertRaises(soap_contract.ContractError):
                    bad.validator()

    def test_unsafe_or_wrong_documents(self):
        for text in ('<a/>', 'no xml', '<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>', '<description xmlns="http://www.w3.org/ns/wsdl"/>'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                soap_contract.Contract(text)

    def test_request_uses_the_operation(self):
        with Upstream(lambda handler, body: (200, {'Content-Type': 'text/xml'}, REPLY.encode())) as server:
            text = wsdl(server.url + '/orders')
            for message in (envelope(ORDER), ORDER, {'id': 7}, {'GetOrder': {'id': 7}}):
                with self.subTest(message=message):
                    result = run_soap({'wsdlContent': text, 'operationName': 'GetOrder', 'envelope': message, 'validateSoap': True})
                    self.assertEqual(result.status, 'completed', result.logs)
                    sent = server.seen[-1]
                    self.assertEqual((sent['path'], sent['headers']['soapaction']), ('/orders', '"urn:service/GetOrder"'))
                    self.assertEqual(soap_contract.Contract(text).errors(sent['body']), [])
            count = len(server.seen)
            result = run_soap({'wsdlContent': text, 'operationName': 'GetOrder', 'envelope': {'id': 'seven'}, 'validateSoap': True})
            self.assertEqual((result.status, len(server.seen)), ('failed', count))
            self.assertIn('seven', str(result.logs))
            self.assertEqual(run_soap({'wsdlContent': text, 'operationName': 'Nope', 'envelope': ORDER}).status, 'failed')
            self.assertEqual(run_soap({'wsdlContent': text, 'operationName': 'GetOrder', 'soapVersion': '1.2', 'envelope': ORDER}).status, 'completed')
            self.assertTrue(server.seen[-1]['headers']['content-type'].startswith('application/soap+xml'))
            # A name that was typed before WSDLs were read must not stop a call that has everything it needs.
            self.assertEqual(run_soap({'url': server.url, 'wsdl': 'gone.wsdl', 'operationName': 'Old', 'envelope': envelope(ORDER)}).status, 'completed')

    def test_reply_validation(self):
        with Upstream(lambda handler, body: (200, {'Content-Type': 'text/xml'}, REPLY.replace('OPEN', 'LOST').encode())) as server:
            result = run_soap({'wsdlContent': wsdl(server.url), 'operationName': 'GetOrder', 'envelope': ORDER, 'validateSoap': True})
            self.assertEqual(result.status, 'failed')
            self.assertIn('SOAP response validation failed', str(result.logs))

    def test_service_validation(self):
        replies = [REPLY, REPLY.replace('OPEN', 'LOST')]
        with Service(lambda payload: {'body': replies[len(service.payloads) - 1]}, activity={'operation': 'service', 'methods': 'POST', 'wsdlContent': wsdl(), 'validateSoap': True}) as service:
            post = lambda body: httpx.post(service.url + '/in', content=body, headers={'Content-Type': 'text/xml'})
            bad = post(envelope('<GetOrder xmlns="urn:orders"><id>x</id></GetOrder>'))
            self.assertEqual((bad.status_code, len(service.payloads)), (400, 0))
            self.assertIn('Fault', bad.text)
            self.assertEqual(post(envelope(ORDER)).status_code, 200)
            self.assertEqual(service.payloads[0]['operation'], 'GetOrder')
            wrong = post(envelope(ORDER))
            self.assertEqual(wrong.status_code, 500)
            self.assertNotIn('LOST', wrong.text)

    def test_listener_reports_a_bad_wsdl_at_start(self):
        for cfg in ({}, {'wsdlContent': '<a/>'}):
            with self.assertRaises(HTTPFault):
                listener_config({'connectorMode': 'server'}, {'operation': 'service', 'path': '/x', 'methods': 'POST', 'validateSoap': True, **cfg})


class AttachmentTests(unittest.TestCase):
    def test_attachments_round_trip(self):
        data = bytes(range(256)) * 20
        with Service(lambda payload: {'body': REPLY}, activity={'operation': 'service', 'methods': 'POST'}) as service:
            for content in (ORDER, '<Send xmlns="urn:x"><xop:Include xmlns:xop="http://www.w3.org/2004/08/xop/include" href="cid:part1"/></Send>'):
                with self.subTest(content=content):
                    result = run_soap({'url': service.url + '/in', 'envelope': envelope(content), 'soapAction': 'urn:send', 'attachments': [
                        {'contentId': 'part1', 'contentType': 'image/png', 'fileName': 'ä.png', 'binaryContent': base64.b64encode(data).decode()}, {'binaryContent': data}]})
                    self.assertEqual(result.status, 'completed', result.logs)
                    payload = service.payloads[-1]
                    self.assertEqual([(item['contentId'], item['contentType'], base64.b64decode(item['binaryContent'])) for item in payload['attachments']],
                                     [('part1', 'image/png', data), ('attachment-2', 'application/octet-stream', data)])
                    self.assertEqual(payload['attachments'][0]['fileName'], 'ä.png')
                    self.assertIn('Envelope', payload['envelope'])
            self.assertEqual(run_soap({'url': service.url + '/in', 'envelope': envelope(ORDER), 'attachments': [{'binaryContent': 'not base64!'}]}).status, 'failed')


class HostedTests(unittest.TestCase):
    def test_api_documentation_describes_the_key(self):
        from app.api_docs import generate_openapi, postman_collection
        for location in ('header', 'query', 'cookie'):
            cfg = listener_config({'connectorMode': 'server', 'authentication': 'API Key', 'apiKeyLocation': location, 'apiKeyName': 'X-Key', 'apiKeySecret': SECRET},
                                  {'operation': 'listen', 'path': '/orders', 'methods': 'GET'})
            spec = generate_openapi([(('t', 'l'), cfg)])
            self.assertEqual({key: spec['components']['securitySchemes']['MINA_ApiKey'][key] for key in ('type', 'in', 'name')}, {'type': 'apiKey', 'in': location, 'name': 'X-Key'})
            self.assertEqual(spec['paths']['/orders']['get']['security'], [{'MINA_ApiKey': []}])
            collection = json.dumps([spec, postman_collection(spec, 'http://localhost')])
            self.assertIn('{{apiKey}}', collection)
            self.assertNotIn(SECRET, collection)

    def test_studio_preview(self):
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app import main
        from app.models import Project
        security = {'wsSecurity': 'PasswordText', 'wsUsername': 'partner', 'wsPassword': 'secret-word'}
        project = Project.model_validate({'id': 'soap-preview2', 'name': 'Preview', 'tasks': [{'id': 't', 'name': 'T', 'kind': 'starter', 'transitions': [], 'activities': [
            {'id': 'in', 'type': 'soap', 'name': 'In', 'config': {'operation': 'service', 'path': '/svc', 'wsdlContent': wsdl(), 'validateSoap': True,
                                                               'authentication': 'API Key', 'apiKeySecret': SECRET, **security}}]}]})
        seen = []

        class Result:
            status, output, logs, run_id = 'completed', REPLY, [], 'r1'

        async def run(task, payload, *_, **__):
            seen.append(payload)
            return Result()

        async def nothing(*_, **__):
            return None
        with patch.object(main, 'get_project', return_value=project), patch.object(main.runtime, 'run', run), \
                patch.object(main, 'append_project_logs'), patch.object(main, '_publish_runtime_state'), patch.object(main, '_record_execution', nothing):
            client = TestClient(main.app, base_url='http://127.0.0.1:8787')
            url = next(route.path for route in main.app.routes if getattr(route, 'endpoint', None) is main.invoke_listener)
            url = url.replace('{project_id}', 'soap-preview2').replace('{listener_path:path}', 'svc')
            def post(message, key=SECRET, **headers):
                return client.post(url, content=message, headers={'content-type': 'text/xml', 'x-api-key': key, **headers})
            signed = add_ws_security(security, envelope(ORDER))
            self.assertEqual(post(signed, 'wrong').status_code, 401)
            self.assertEqual(post(envelope(ORDER)).status_code, 403)
            self.assertEqual(post(add_ws_security(security, envelope(ORDER.replace('7', 'x')))).status_code, 400)
            answered = post(gzip.compress(signed.encode()), **{'content-encoding': 'gzip'})
            self.assertEqual((answered.status_code, answered.text), (200, REPLY))
            Result.output = REPLY.replace('OPEN', 'LOST')
            self.assertEqual(post(signed).status_code, 500)
        self.assertEqual(seen[0]['operation'], 'GetOrder')
        self.assertNotIn('secret-word', json.dumps(seen, default=str))
        self.assertNotIn(SECRET, json.dumps(seen, default=str))

    def test_studio_describes_a_wsdl(self):
        from fastapi.testclient import TestClient
        from app import main
        client = TestClient(main.app, base_url='http://127.0.0.1:8787')
        described = client.post('/api/wsdl/describe', json={'wsdlContent': wsdl()})
        self.assertEqual((described.status_code, described.json()['operations'][0]['name']), (200, 'GetOrder'))
        for body in ({}, {'wsdlContent': '<a/>'}, {'wsdl': 'missing.wsdl'}):
            refused = client.post('/api/wsdl/describe', json=body)
            self.assertEqual(refused.status_code, 400)
            self.assertIsInstance(refused.json()['detail'], str)

    def test_the_exported_application_has_every_feature(self):
        import subprocess
        import sys
        from app.models import Project
        from app.raw_python import engine_python_files
        def reply(handler, body):
            if handler.path.startswith('/rows'):
                page = int(urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)['page'][0])
                return 200, {'Content-Type': 'application/json'}, json.dumps([{'id': page}] if page < 4 else []).encode()
            return 200, {'Content-Type': 'text/xml'}, REPLY.encode()
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        security = {'wsSecurity': 'PasswordDigest', 'wsUsername': 'partner', 'wsPassword': 'word'}
        with Upstream(reply) as upstream, tempfile.TemporaryDirectory() as folder:
            project = Project.model_validate({'id': 'features-export', 'name': 'Features export',
                'resources': [{'id': 'web', 'name': 'Web', 'type': 'http', 'config': {'host': '127.0.0.1', 'port': port, 'authentication': 'API Key', 'apiKeySecret': 'k1'}}],
                'tasks': [{'id': 't', 'name': 'T', 'kind': 'starter', 'activities': [
                    {'id': 'in', 'type': 'soap', 'name': 'In', 'config': {'resourceId': 'web', 'operation': 'service', 'path': '/svc', 'wsdlContent': wsdl(), 'validateSoap': True, 'compressResponses': True, **security}},
                    {'id': 'rows', 'type': 'rest', 'name': 'Rows', 'config': {'operation': 'invoke', 'method': 'GET', 'url': upstream.url + '/rows', 'pagination': 'page',
                                                                          'authentication': 'AWS Signature V4', **AwsTests.AWS}},
                    {'id': 'call', 'type': 'soap', 'name': 'Call', 'config': {'operation': 'request_reply', 'wsdlContent': wsdl(upstream.url + '/orders'), 'operationName': 'GetOrder', 'validateSoap': True,
                        'compressRequest': True, **security, 'inputMappings': {'envelope': '${input.envelope}', 'attachments': '${activities.rows.output.none}'}}},
                    {'id': 'out', 'type': 'http_response', 'name': 'Out', 'config': {'statusCode': 200, 'contentType': 'text/xml', 'inputMappings': {'body': '${activities.call.output.body}'}}}],
                    'transitions': [{'id': 'a', 'source': 'in', 'target': 'rows'}, {'id': 'b', 'source': 'rows', 'target': 'call'}, {'id': 'c', 'source': 'call', 'target': 'out'}]}]})
            for name, data in engine_python_files(project.model_dump(), {'local': []}).items():
                target = Path(folder, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            driver = Path(folder, 'check.py')
            driver.write_text(f'''import asyncio, httpx
from application.main import run_application
async def check():
    job = asyncio.create_task(run_application('local'))
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            for _ in range(60):
                if job.done(): await job
                try:
                    answer = await client.post('http://127.0.0.1:{port}/svc', content={add_ws_security(security, envelope(ORDER))!r}, headers={{'content-type': 'text/xml', 'x-api-key': 'k1'}}, timeout=10); break
                except httpx.ConnectError: await asyncio.sleep(.05)
            assert (answer.status_code, answer.text) == (200, {REPLY!r}), answer.text
    finally:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
asyncio.run(check())
''', encoding='utf-8')
            result = subprocess.run([sys.executable, str(driver)], cwd=folder, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-3000:])
            self.assertEqual([seen['path'] for seen in upstream.seen], ['/rows?page=1', '/rows?page=2', '/rows?page=3', '/rows?page=4', '/orders'])
            self.assertTrue(upstream.seen[0]['headers']['authorization'].startswith('AWS4-HMAC-SHA256'))
            self.assertIn(b'UsernameToken', gzip.decompress(upstream.seen[-1]['body']))


if __name__ == '__main__':
    unittest.main()
