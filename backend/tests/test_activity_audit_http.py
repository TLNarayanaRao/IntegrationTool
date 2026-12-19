"""Regression tests from the HTTP, REST and SOAP activity audit.

Each test runs against a real local http.server or the ASGI listener app.
"""
import asyncio, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx

from app import http_transport as transport
from app.http_server import ListenerApp, listener_config
from app.models import Project
from app.runtime import WorkflowRuntime

SOAP11 = 'http://schemas.xmlsoap.org/soap/envelope/'
SOAP12 = 'http://www.w3.org/2003/05/soap-envelope'
FAULT11 = (f'<?xml version="1.0" encoding="utf-8"?><soap:Envelope xmlns:soap="{SOAP11}"><soap:Body><soap:Fault>'
           '<faultcode>soap:Client</faultcode><faultstring>Unknown order</faultstring>'
           '<detail><e:Error xmlns:e="urn:e">42</e:Error></detail></soap:Fault></soap:Body></soap:Envelope>').encode()
FAULT12 = (f'<env:Envelope xmlns:env="{SOAP12}"><env:Body><env:Fault><env:Code><env:Value>env:Sender</env:Value>'
           '<env:Subcode><env:Value>m:BadOrder</env:Value></env:Subcode></env:Code>'
           '<env:Reason><env:Text xml:lang="en">Order rejected</env:Text></env:Reason></env:Fault></env:Body></env:Envelope>').encode()


class Upstream:
    """Local HTTP/1.1 server recording each request."""

    def __init__(self):
        self.seen = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def handle_any(self):
                body = self.rfile.read(int(self.headers.get('content-length') or 0))
                owner.seen.append({'path': self.path, 'headers': self.headers, 'body': body})
                status, media, data = 200, 'text/xml; charset=utf-8', b'<ok/>'
                if self.path.startswith('/fault11'):
                    status, data = 500, FAULT11
                elif self.path.startswith('/fault12'):
                    status, media, data = 500, 'application/soap+xml; charset=utf-8', FAULT12
                elif self.path.startswith('/plain500'):
                    status, data = 500, b'<html>down</html>'
                self.send_response(status)
                self.send_header('Content-Type', media)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = handle_any

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def run_activity(kind, config, catch=False):
    activities = [{'id': 'Start', 'name': 'Start', 'type': 'start', 'config': {}},
                  {'id': 'Call', 'name': 'Call', 'type': kind, 'config': config},
                  {'id': 'End', 'name': 'End', 'type': 'end', 'config': {}}]
    transitions = [{'id': 't1', 'source': 'Start', 'target': 'Call'}, {'id': 't2', 'source': 'Call', 'target': 'End'}]
    if catch:
        activities += [{'id': 'Catch', 'name': 'Catch', 'type': 'catch', 'config': {'catchAll': True}},
                       {'id': 'Handled', 'name': 'Handled', 'type': 'end', 'config': {}}]
        transitions.append({'id': 't3', 'source': 'Catch', 'target': 'Handled'})
    project = Project.model_validate({'id': 'audit', 'name': 'Audit', 'resources': [], 'tasks': [
        {'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [], 'activities': activities, 'transitions': transitions}]})
    return asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, {}, {}, project=project))


class OutboundHeaderTests(unittest.TestCase):
    def setUp(self):
        self.upstream = Upstream()
        self.addCleanup(self.upstream.close)

    def test_crlf_in_repeated_header_value_is_a_configuration_fault(self):
        # str(list) escaped the CR/LF, so the guard missed it and h11 failed with HTTP_CONNECTIVITY.
        with self.assertRaises(transport.HTTPFault) as raised:
            transport.request({'url': self.upstream.url + '/x', 'headers': {'X-Tag': ['ok', 'bad\r\nInjected: 1']}})
        self.assertEqual(raised.exception.fault_type, 'HTTP_CONFIGURATION')
        self.assertEqual(self.upstream.seen, [])

    def test_crlf_in_sse_last_event_id_is_a_configuration_fault(self):
        with self.assertRaises(transport.HTTPFault) as raised:
            transport.request({'operation': 'sse_read', 'url': self.upstream.url + '/sse', 'lastEventId': '7\r\nX-Evil: 1'})
        self.assertEqual(raised.exception.fault_type, 'HTTP_CONFIGURATION')


class SoapRequestReplyTests(unittest.TestCase):
    def setUp(self):
        self.upstream = Upstream()
        self.addCleanup(self.upstream.close)

    def test_soap12_envelope_uses_soap_xml_media_type_with_action_parameter(self):
        envelope = f'<env:Envelope xmlns:env="{SOAP12}"><env:Body><m:Get xmlns:m="urn:m"/></env:Body></env:Envelope>'
        result = run_activity('soap', {'operation': 'request_reply', 'url': self.upstream.url + '/svc',
                                       'soapAction': 'urn:Get', 'envelope': envelope})
        self.assertEqual(result.status, 'completed', result.logs)
        headers = self.upstream.seen[-1]['headers']
        self.assertEqual(headers['Content-Type'], 'application/soap+xml; charset=utf-8; action="urn:Get"')
        self.assertIsNone(headers.get('SOAPAction'))

    def test_soap11_envelope_sends_quoted_soapaction(self):
        envelope = f'<soap:Envelope xmlns:soap="{SOAP11}"><soap:Body/></soap:Envelope>'
        for action, expected in (('urn:Get', '"urn:Get"'), ('"urn:Get"', '"urn:Get"'), (None, '""')):
            with self.subTest(action=action):
                config = {'operation': 'request_reply', 'url': self.upstream.url + '/svc', 'envelope': envelope}
                if action:
                    config['soapAction'] = action
                result = run_activity('soap', config)
                self.assertEqual(result.status, 'completed', result.logs)
                headers = self.upstream.seen[-1]['headers']
                self.assertEqual(headers['Content-Type'], 'text/xml; charset=utf-8')
                self.assertEqual(headers['SOAPAction'], expected)

    def test_soap_faults_raise_documented_soap_fault_type(self):
        envelope = f'<soap:Envelope xmlns:soap="{SOAP11}"><soap:Body/></soap:Envelope>'
        for path, code, message, extra in (('/fault11', 'soap:Client', 'Unknown order', {'faultActor': None}),
                                           ('/fault12', 'env:Sender', 'Order rejected', {'subcodes': ['m:BadOrder']})):
            with self.subTest(path=path):
                result = run_activity('soap', {'operation': 'request_reply', 'url': self.upstream.url + path,
                                               'soapAction': 'urn:Get', 'envelope': envelope}, catch=True)
                self.assertEqual(result.status, 'completed', result.logs)
                fault = result.output
                self.assertEqual(fault['type'], 'SOAP_FAULT')
                self.assertEqual(fault['code'], code)
                self.assertIn(message, fault['message'])
                self.assertEqual(fault['details']['statusCode'], 500)
                self.assertEqual(fault['details']['faultString'], message)
                for key, value in extra.items():
                    self.assertEqual(fault['details'][key], value)

    def test_non_fault_error_status_still_raises_http_status_fault(self):
        result = run_activity('soap', {'operation': 'request_reply', 'url': self.upstream.url + '/plain500',
                                       'envelope': '<Envelope/>'}, catch=True)
        self.assertEqual((result.output['type'], result.output['code']), ('HTTP_SERVER_ERROR', '500'))
        relaxed = run_activity('soap', {'operation': 'request_reply', 'url': self.upstream.url + '/fault11',
                                        'envelope': '<Envelope/>', 'raiseForStatus': False})
        self.assertEqual(relaxed.status, 'completed', relaxed.logs)
        self.assertEqual(relaxed.output['statusCode'], 500)

    def test_soap11_fault_detail_is_returned(self):
        from app.http_messages import soap_fault
        fault = soap_fault(FAULT11)
        self.assertEqual(fault['faultCode'], 'soap:Client')
        self.assertIn('42', fault['detail'])
        self.assertIsNone(soap_fault(b'<!DOCTYPE x [<!ENTITY a "b">]><x/>'))
        self.assertIsNone(soap_fault('<ok/>'))


class ListenerAuditTests(unittest.TestCase):
    def call(self, activity, handler, method, url, **kwargs):
        cfg = listener_config({}, activity)

        async def scenario():
            app = ListenerApp([(None, cfg)], handler, cfg, warm_workers=False)
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                    return await client.request(method, url, **kwargs)
            finally:
                app.executor.shutdown(wait=False)
        return asyncio.run(scenario())

    def test_soap_service_replies_with_an_xml_media_type(self):
        envelope = f'<soap:Envelope xmlns:soap="{SOAP11}"><soap:Body/></soap:Envelope>'

        async def handler(metadata, payload):
            return {'__httpResponse': True, 'statusCode': 200, 'headers': {}, 'body': envelope}
        for request_type, expected in (('text/xml; charset=utf-8', 'text/xml; charset=utf-8'),
                                       ('application/soap+xml', 'application/soap+xml; charset=utf-8')):
            with self.subTest(request_type=request_type):
                response = self.call({'operation': 'service', 'path': '/svc', 'methods': ['POST']}, handler, 'POST', '/svc',
                                     content=envelope, headers={'content-type': request_type})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers['content-type'], expected)
                self.assertEqual(response.text, envelope)

    def test_encoded_slash_stays_inside_one_uri_parameter(self):
        async def handler(metadata, payload):
            return payload['pathParameters']
        activity = {'path': '/items/{id}', 'methods': ['GET']}
        for raw, expected in (('/items/a%2Fb', 'a/b'), ('/items/a%2fb%20c', 'a/b c'), ('/items/caf%C3%A9', 'café')):
            with self.subTest(raw=raw):
                response = self.call(activity, handler, 'GET', raw)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), {'id': expected})
        self.assertEqual(self.call(activity, handler, 'GET', '/items/a/b').status_code, 404)


class SoapPreviewResponseTests(unittest.TestCase):
    def request(self, content_type):
        from starlette.requests import Request
        return Request({'type': 'http', 'method': 'POST', 'path': '/', 'headers': [(b'content-type', content_type.encode())]})

    def test_preview_reply_keeps_xml_media_type_and_repeated_headers(self):
        from app.main import _soap_preview_response
        envelope = '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"/>'
        response = _soap_preview_response(self.request('text/xml'), {'__httpResponse': True, 'statusCode': 200, 'body': envelope,
                                                                     'headers': {'set-cookie': ['a=1', 'b=2']}})
        self.assertEqual(response.headers['content-type'], 'text/xml; charset=utf-8')
        self.assertEqual(response.headers.getlist('set-cookie'), ['a=1', 'b=2'])
        self.assertEqual(response.body, envelope.encode())
        response = _soap_preview_response(self.request('application/soap+xml'), envelope)
        self.assertEqual(response.headers['content-type'], 'application/soap+xml; charset=utf-8')
        self.assertEqual(response.body, envelope.encode())
        response = _soap_preview_response(self.request('text/xml'), {'__httpResponse': True, 'statusCode': 202, 'body': b'\x00\x01',
                                                                     'headers': {'Content-Type': 'application/octet-stream'}})
        self.assertEqual((response.status_code, response.body, response.headers['content-type']),
                         (202, b'\x00\x01', 'application/octet-stream'))


if __name__ == '__main__':
    unittest.main()
