"""SOAP envelopes, MIME bodies, response messages and the shared listener, by specification."""
import base64
import gzip
import json
import tempfile
import unittest
import zlib
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

import httpx

from app import http_listener as listener, http_messages as messages
from app.http_server import ListenerApp, listener_config
from app.http_transport import HTTPFault

SOAP11 = '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>%s</s:Body></s:Envelope>'
SOAP12 = '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body>%s</s:Body></s:Envelope>'


class SoapRequests(unittest.TestCase):
    def test_versions(self):
        for envelope, version in ((SOAP11 % '', '1.1'), (SOAP12 % '', '1.2'), ((SOAP12 % '').encode(), '1.2'), ('<x', '1.1'), (None, '1.1')):
            with self.subTest(envelope=envelope):
                self.assertEqual(messages.soap_version(envelope), version)

    def test_a_doctype_inside_cdata_is_text(self):
        # Was: the DTD check searches the raw text, so an HTML page carried in CDATA hides the whole envelope
        # and a SOAP 1.2 message is sent as text/xml (XML 1.0 section 2.7: CDATA content is character data).
        self.assertEqual(messages.soap_version(SOAP12 % '<a><![CDATA[<!DOCTYPE html><p/>]]></a>'), '1.2')

    def test_a_real_doctype_is_never_parsed(self):
        self.assertIsNone(messages.soap_fault('<!DOCTYPE x [<!ENTITY e "x">]>' + SOAP11 % '<s:Fault/>'))

    def test_soap_11_action_is_a_quoted_header(self):
        headers = messages.soap_request_headers(SOAP11 % '', action='urn:a')
        self.assertEqual(headers, {'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': '"urn:a"'})
        self.assertEqual(messages.soap_request_headers(SOAP11 % '')['SOAPAction'], '""')
        self.assertEqual(messages.soap_request_headers(SOAP11 % '', {'soapaction': 'old'}, action='"urn:b"')['SOAPAction'], '"urn:b"')

    def test_soap_12_action_is_a_media_type_parameter(self):
        headers = messages.soap_request_headers(SOAP12 % '', action='urn:a')
        self.assertEqual(headers, {'Content-Type': 'application/soap+xml; charset=utf-8; action="urn:a"'})
        kept = messages.soap_request_headers(SOAP12 % '', {'content-type': 'application/soap+xml; action="x"'}, action='y')
        self.assertEqual(kept, {'content-type': 'application/soap+xml; action="x"'})

    def test_operation_name(self):
        self.assertEqual(messages.soap_operation(SOAP11 % '<m:Get xmlns:m="urn:m"/>', {'soapaction': '"other"'}), 'Get')
        self.assertEqual(messages.soap_operation(SOAP11 % '', {'soapaction': '"urn:a"'}), 'urn:a')
        self.assertEqual(messages.soap_operation(SOAP12 % '', {'content-type': 'application/soap+xml; action="urn:a"'}), 'urn:a')
        self.assertIsNone(messages.soap_operation(SOAP11 % '', {'soapaction': '""'}))

    def test_a_quoted_action_may_contain_a_semicolon(self):
        # Was: the value is cut at ";" although it is inside the quoted string (RFC 9110 section 5.6.4).
        self.assertEqual(messages.soap_operation(SOAP12 % '', {'content-type': 'application/soap+xml; action="urn:a;b"'}), 'urn:a;b')


class SoapFaults(unittest.TestCase):
    def test_soap_11_fault(self):
        fault = messages.soap_fault(SOAP11 % ('<s:Fault><faultcode>s:Server</faultcode><faultstring> Down </faultstring>'
                                              '<faultactor>urn:x</faultactor><detail><e>1</e><e>2</e></detail></s:Fault>'))
        self.assertEqual(fault, {'soapVersion': '1.1', 'faultCode': 's:Server', 'faultString': 'Down', 'faultActor': 'urn:x',
                                 'detail': '<e>1</e><e>2</e>'})

    def test_soap_12_fault(self):
        fault = messages.soap_fault(SOAP12 % (
            '<s:Fault><s:Code><s:Value>s:Sender</s:Value><s:Subcode><s:Value>m:A</s:Value><s:Subcode><s:Value>m:B</s:Value>'
            '</s:Subcode></s:Subcode></s:Code><s:Reason><s:Text xml:lang="en">No</s:Text></s:Reason><s:Role>urn:r</s:Role>'
            '<s:Detail>text</s:Detail></s:Fault>'))
        self.assertEqual(fault, {'soapVersion': '1.2', 'faultCode': 's:Sender', 'subcodes': ['m:A', 'm:B'], 'faultString': 'No',
                                 'role': 'urn:r', 'detail': 'text'})

    def test_other_documents_are_not_faults(self):
        for value in (SOAP11 % '<ok/>', '<Fault/>', 'text', '', None, b'\xff\xfe', '<s:Envelope xmlns:s="urn:other"/>'):
            with self.subTest(value=value):
                self.assertIsNone(messages.soap_fault(value))

    def test_a_fault_that_quotes_a_web_page_is_still_a_fault(self):
        # Was: gateways quote the HTML error page in CDATA; the fault is missed and the call counts as a success.
        fault = messages.soap_fault(SOAP11 % ('<s:Fault><faultcode>s:Server</faultcode>'
                                              '<faultstring><![CDATA[<!DOCTYPE html><h1>502</h1>]]></faultstring></s:Fault>'))
        self.assertEqual((fault or {}).get('faultCode'), 's:Server')

    def test_written_faults_are_read_back(self):
        for soap12, client, code in ((False, False, 'soap:Server'), (False, True, 'soap:Client'), (True, False, 'env:Receiver'),
                                     (True, True, 'env:Sender')):
            with self.subTest(code):
                fault = messages.soap_fault(messages.soap_fault_envelope('a < b & "c" é', soap12, client))
                self.assertEqual((fault['faultCode'], fault['faultString']), (code, 'a < b & "c" é'))

    def test_a_fault_message_with_control_characters_is_well_formed(self):
        # Was: XML 1.0 section 2.2 does not allow U+000B; the client gets a fault it cannot parse.
        self.assertIsNotNone(messages.soap_fault(messages.soap_fault_envelope('bad \x0b value')))

    def test_a_fault_message_with_a_lone_surrogate_can_be_sent(self):
        # Was: a JSON "\ud800" quoted in a message raises UnicodeEncodeError while the fault is written.
        self.assertIsNotNone(messages.soap_fault(messages.soap_fault_envelope('bad \ud800 value')))


class SoapAttachments(unittest.TestCase):
    def message(self, start='', charset='utf-8'):
        root = b'<?xml version="1.0" encoding="iso-8859-1"?><a>\xe9</a>' if not charset else '<a>é</a>'.encode(charset)
        media = 'multipart/related; boundary=B; type="application/xop+xml"' + (f'; start="{start}"' if start else '')
        raw = (b'--B\r\nContent-Type: application/pdf\r\nContent-ID: <doc>\r\nContent-Disposition: attachment; filename="../x/a.pdf"'
               b'\r\nContent-Transfer-Encoding: base64\r\n\r\nAAH/\r\n--B\r\nContent-Type: application/xop+xml'
               + (f'; charset={charset}'.encode() if charset else b'') + b'\r\nContent-ID: <root>\r\n\r\n' + root + b'\r\n--B--\r\n')
        return messages.soap_multipart(media, raw)

    def test_the_start_parameter_selects_the_envelope(self):
        """RFC 2387 section 3.2."""
        envelope, attachments = self.message('<root>', 'iso-8859-1')
        self.assertEqual(envelope, '<a>é</a>')
        self.assertEqual(attachments, [{'contentId': 'doc', 'contentType': 'application/pdf', 'fileName': 'a.pdf', 'binaryContent': 'AAH/'}])

    def test_the_envelope_may_declare_its_encoding(self):
        self.assertIn('é', self.message('<root>', '')[0])

    def test_an_unknown_charset_is_a_clear_error(self):
        raw = b'--B\r\nContent-Type: text/xml; charset=nope\r\n\r\n<a/>\r\n--B--\r\n'
        with self.assertRaisesRegex(ValueError, 'invalid encoding'):
            messages.soap_multipart('multipart/related; boundary=B', raw)

    def test_xml_encoding(self):
        """RFC 7303: byte order mark, then the XML declaration."""
        for raw, media, expected in ((b'\xef\xbb\xbf<a/>', 'text/xml', 'utf-8-sig'), ('<a/>'.encode('utf-16'), 'application/xml', 'utf-16'),
                                     (b"<?xml version='1.0' encoding='ISO-8859-2'?><a/>", 'a/b+xml', 'ISO-8859-2'),
                                     (b'<?xml version="1.0" encoding="base64"?><a/>', 'text/xml', None), (b'<a/>', 'text/xml', None),
                                     (b'<?xml version="1.0" encoding="latin1"?><a/>', 'text/plain', None)):
            with self.subTest(raw=raw):
                self.assertEqual(messages.xml_encoding(raw, media), expected)


def envelope(**settings):
    headers = settings.pop('headers', {})
    return {'mimePart': [{**settings, 'mimeHeaders': headers}]}


class MimeBodies(unittest.TestCase):
    def parts(self, value, **options):
        raw, media = messages.mime_body(value, 100_000, **options)
        return messages.parse_mime_entity(media, raw)

    def content(self, transfer, data):
        entity = self.parts(envelope(binaryContent=data, headers={'content-transfer-encoding': transfer}))
        return next(entity.iter_parts()).get_payload(decode=True)

    def test_base64_keeps_every_byte(self):
        self.assertEqual(self.content('base64', bytes(range(256))), bytes(range(256)))

    def test_other_transfer_encodings_keep_every_byte(self):
        # Was: LF becomes CRLF in binary, 8bit and quoted-printable parts, which corrupts files.
        # RFC 2045 section 2.9 and 6.7: binary data is not transformed; quoted-printable must encode LF as =0A.
        for transfer in ('binary', 'quoted-printable'):
            with self.subTest(transfer):
                self.assertEqual(self.content(transfer, b'\x01\n\xff'), b'\x01\n\xff')

    def test_text_parts(self):
        part = next(self.parts(envelope(textContent='café')).iter_parts())
        self.assertEqual((part.get_content_type(), part.get_content().strip()), ('text/plain', 'café'))

    def test_media_type_parameters_may_contain_a_slash(self):
        # Was: Message.set_type counts every "/", so the standard MTOM root type fails with an empty message.
        media = 'application/xop+xml; charset=UTF-8; type="text/xml"'
        part = next(self.parts(envelope(textContent='<a/>', headers={'content-type': media})).iter_parts())
        self.assertEqual((part.get_content_type(), part.get_param('type')), ('application/xop+xml', 'text/xml'))

    def test_the_body_type_may_have_a_parameter_with_a_slash(self):
        # Was: same failure for the request body that becomes the first part.
        entity = self.parts(envelope(textContent='x'), body='<a/>', body_type='application/xop+xml; type="text/xml"')
        self.assertEqual(next(entity.iter_parts()).get_content_type(), 'application/xop+xml')

    def test_multipart_related_keeps_its_type_parameter(self):
        # Was: every parameter of the configured multipart type is dropped; RFC 2387 section 3.1 requires "type".
        _, media = messages.mime_body(envelope(textContent='x'), 1000, body='<a/>', body_type='multipart/related; type="text/xml"')
        self.assertRegex(media, r'type="?text/xml')

    def test_nested_envelope(self):
        entity = self.parts(envelope(mimeEnvelopeElement=envelope(textContent='x')))
        inner = next(entity.iter_parts())
        self.assertEqual((inner.get_content_type(), len(list(inner.iter_parts()))), ('multipart/mixed', 1))

    def test_nested_envelope_with_its_own_media_type(self):
        # Was: a mapped Content-Type of a nested envelope is added as a second header and the activity fails.
        entity = self.parts(envelope(mimeEnvelopeElement=envelope(textContent='x'), headers={'content-type': 'multipart/alternative'}))
        self.assertEqual(next(entity.iter_parts()).get_content_type(), 'multipart/alternative')

    def test_body_is_the_first_part(self):
        entity = self.parts(envelope(textContent='x'), body={'n': Decimal('98765432109876543.21')})
        first = next(entity.iter_parts())
        self.assertEqual((first.get_content_type(), first.get_payload(decode=True)), ('application/json', b'{"n": 98765432109876543.21}'))

    def test_faults(self):
        deep = envelope(textContent='x')
        for _ in range(10):
            deep = envelope(mimeEnvelopeElement=deep)
        for value, message in (({}, 'at least one'), ([], 'object'), (envelope(), 'exactly one'), (deep, 'nesting'),
                               (envelope(textContent='x', binaryContent='AA=='), 'exactly one'),
                               (envelope(textContent='x', headers={'content-transfer-encoding': 'gzip'}), 'Unsupported'),
                               (envelope(textContent='x' * 100_001), 'limit')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                messages.mime_body(value, 100_000)

    def tree(self, raw):
        response = httpx.Response(200, headers={'content-type': 'multipart/mixed; boundary=B'})
        return messages.response_tree(response, raw)['mimeEnvelopeElement']['mimePart']

    def test_response_parts(self):
        parts = self.tree(b'--B\r\nContent-Type: text/plain; charset=iso-8859-1\r\n\r\n\xe9\r\n--B\r\nContent-Type: image/png\r\n'
                          b'Content-Disposition: attachment; filename="../../x.png"\r\n\r\n\x00\r\n--B--\r\n')
        self.assertEqual((parts[0]['textContent'], parts[1]['binaryContent'], parts[1]['fileName']), ('é', 'AA==', 'x.png'))

    def test_an_attached_email_keeps_its_content(self):
        # Was: message/rfc822 is opened as an envelope, so the attached file itself is no longer available.
        content = b'Subject: x\r\n\r\nhi'
        part = self.tree(b'--B\r\nContent-Type: message/rfc822\r\n\r\n' + content + b'\r\n--B--\r\n')[0]
        self.assertEqual(base64.b64decode(part.get('binaryContent', '')), content)


class ResponseMessages(unittest.TestCase):
    def test_status_sources(self):
        for config, status in (({}, 200), ({'statusCode': '404'}, 404), ({'HTTPHeaders': {'StatusLine': 'HTTP/1.1 201 Created'}}, 201),
                               ({'HTTPHeaders': {'StatusLine': {'statusCode': 202}}}, 202), ({'HTTPHeaders': {'StatusLine': '409'}}, 409)):
            with self.subTest(config=config):
                self.assertEqual(messages.response_message(config)['statusCode'], status)

    def test_invalid_status(self):
        for status in (99, 600, True, 'ok', '20', 200.5, None):
            with self.subTest(status=status), self.assertRaises(ValueError):
                messages.response_message({'statusCode': status})

    def test_reason_phrase_with_spaces(self):
        line = messages.response_message({'HTTPHeaders': {'StatusLine': 'HTTP/1.1 404 Not Here Today'}})['statusLine']
        self.assertEqual(line, {'httpVersion': 'HTTP/1.1', 'reasonPhrase': 'Not Here Today', 'statusCode': 404})

    def test_header_values(self):
        headers = messages.response_message({'headers': {'X-A': True, 'X-B': [1, 'b'], 'X-C': 1.5}, 'contentType': 'text/csv'})['headers']
        self.assertEqual(headers, {'x-a': 'true', 'x-b': ['1', 'b'], 'x-c': '1.5', 'content-type': 'text/csv'})

    def test_an_exact_decimal_is_a_header_value(self):
        # Was: 12345678901234567.89 of a JSON body is a Decimal and is refused, while 1.5 is accepted.
        for read in (lambda value: messages.response_message({'headers': {'x': value}})['headers'],
                     lambda value: messages.header_values({'DynamicHeaders': [{'name': 'x', 'value': value}]})):
            with self.subTest(read=read):
                self.assertEqual(read(Decimal('12345678901234567.89')), {'x': '12345678901234567.89'})

    def test_header_injection(self):
        for headers in ({'X-A': 'a\r\nb'}, {'X A': '1'}, {'': '1'}, {'X-A': '\x7f'}, {'X-A': '\ud83d'}, {'X-A': {}}, {'content-type': ['a', 'b']}):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                messages.response_message({'headers': headers})
        self.assertEqual(messages.response_message({'headers': {'X-A': '\u20ac'}})['headers'], {'x-a': '\u20ac'})  # sent as UTF-8

    def test_cookies_and_dynamic_headers_accumulate(self):
        headers = messages.response_message({'HTTPHeaders': {'Cookies': ['a=1', 'b=2']}, 'DynamicHTTPHeaders': {'Headers': [
            {'headerName': 'Set-Cookie', 'headerValue': 'c=3'}, {'headerName': 'X', 'headerValue': '1'}, {'headerName': 'x', 'headerValue': '2'},
            {'headerName': '', 'headerValue': ''}]}})['headers']
        self.assertEqual(headers, {'set-cookie': ['a=1', 'b=2', 'c=3'], 'x': ['1', '2']})

    def test_request_dynamic_headers(self):
        rows = [{'name': 'Cookie', 'value': 'a=1'}, {'name': 'cookie', 'value': 'b=2'}, {'name': 'X', 'value': [1, 2]}]
        self.assertEqual(messages.header_values({'Accept': 'a/b', 'DynamicHeaders': rows}),
                         {'accept': 'a/b', 'cookie': 'a=1; b=2', 'x': ['1', '2']})
        with self.assertRaisesRegex(ValueError, 'non-repeating'):
            messages.header_values({'DynamicHeaders': [{'name': 'Accept', 'value': ['a', 'b']}]})


class RequestTrees(unittest.TestCase):
    def config(self, settings, **base):
        return messages.request_config({**base, 'RestInputRequest': {'Config': settings}})

    def test_query_string(self):
        self.assertEqual(self.config({'QueryString': '?a=1&a=2&b=&c=%C3%A9+x'})['query'], {'a': ['1', '2'], 'b': '', 'c': 'é x'})

    def test_host_and_port_replace_only_the_authority(self):
        self.assertEqual(self.config({'host': 'new', 'port': 81}, url='http://old:1/p?q=1')['url'], 'http://new:81/p?q=1')
        self.assertEqual(self.config({'host': '::1', 'port': '81', 'scheme': 'https'})['baseUrl'], 'https://[::1]:81')

    def test_invalid_port(self):
        for port in (0, 65536, 'x', True, -1, 1.5):
            with self.subTest(port=port), self.assertRaises(ValueError):
                self.config({'port': port})

    def test_mapped_headers_replace_defaults_without_case(self):
        result = messages.request_config({'headers': {'X-A': '1', 'x-b': '2'}, 'contentType': 'a/b',
                                          'RestInputRequest': {'Headers': {'x-a': '3', 'Content-Type': 'c/d'}}})
        self.assertEqual(result['headers'], {'x-a': '3', 'x-b': '2', 'content-type': 'c/d'})
        self.assertNotIn('contentType', result)


class ListenerHelpers(unittest.TestCase):
    def test_byte_ranges(self):
        """RFC 9110 section 14.1.2, for a file of 10 bytes."""
        for value, expected in (('bytes=0-4', (0, 4)), ('bytes=-3', (7, 9)), ('bytes=5-', (5, 9)), ('bytes=-99', (0, 9)), ('bytes=9-99', (9, 9)),
                                ('BYTES=0-0', (0, 0)), ('bytes=-0', ()), ('bytes=10-', ()), ('bytes=4-2', None), ('items=0-1', None),
                                ('bytes=0-1,3-4', None), ('bytes=-', None), ('bytes=a-b', None)):
            with self.subTest(value):
                self.assertEqual(listener.requested_byte_range({'range': value}, {}, 10), expected)

    def test_an_empty_file_has_no_satisfiable_range(self):
        for value in ('bytes=0-', 'bytes=-1'):
            self.assertEqual(listener.requested_byte_range({'range': value}, {}, 0), ())

    def test_if_range_needs_the_same_strong_validator(self):
        """RFC 9110 section 13.1.5."""
        for validator, expected in (('"a"', (0, 1)), ('"b"', None), ('W/"a"', None), ('Tue, 15 Nov 1994 12:45:26 GMT', None)):
            with self.subTest(validator):
                self.assertEqual(listener.requested_byte_range({'range': 'bytes=0-1', 'if-range': validator}, {'etag': '"a"'}, 10), expected)
        self.assertIsNone(listener.requested_byte_range({'range': 'bytes=0-1', 'if-range': 'W/"a"'}, {'etag': 'W/"a"'}, 10))

    def test_accept_encoding(self):
        """RFC 9110 section 12.5.3."""
        for value, expected in ((None, False), ('gzip', True), ('GZIP;q=0.1', True), ('gzip;q=0', False), ('*', True), ('*;q=0', False),
                                ('gzip;q=0, *', False), ('br, x-gzip', True), ('identity', False), (['br', 'gzip'], True), ('gzip;q=x', False)):
            with self.subTest(value=value):
                self.assertEqual(listener.accepts_gzip(value), expected)

    def inflate(self, coding, raw, limit=1000):
        return listener.decompressed({'maxRequestBodyBytes': limit}, {'content-encoding': coding}, raw)

    def test_content_codings(self):
        raw_deflate = zlib.compressobj(wbits=-15)
        raw_deflate = raw_deflate.compress(b'abc') + raw_deflate.flush()
        for coding, raw in (('gzip', gzip.compress(b'abc')), ('X-GZIP', gzip.compress(b'a') + gzip.compress(b'bc')), ('deflate', zlib.compress(b'abc')),
                            ('deflate', raw_deflate), ('identity', b'abc'), ('', b'abc'), ('identity, gzip', gzip.compress(b'abc'))):
            with self.subTest(coding):
                self.assertEqual(self.inflate(coding, raw), b'abc')

    def test_unusable_codings(self):
        good = gzip.compress(b'x' * 100)
        for coding, raw, status in (('br', good, 415), ('gzip, gzip', good, 415), ('gzip', good[:-9], 400), ('gzip', b'text', 400), ('deflate', b'\xff', 400)):
            with self.subTest(coding=coding, status=status), self.assertRaises(HTTPFault) as raised:
                self.inflate(coding, raw)
            self.assertEqual(raised.exception.status, status)

    def test_the_limit_applies_to_the_inflated_body(self):
        self.assertEqual(len(self.inflate('gzip', gzip.compress(b'x' * 100), 100)), 100)
        with self.assertRaises(HTTPFault) as raised:
            self.inflate('gzip', gzip.compress(b'x' * 101), 100)
        self.assertEqual(raised.exception.status, 413)

    def test_encoded_headers_refuse_injection(self):
        self.assertEqual(listener.encoded_headers({'X-A': ['1', 2]}), [(b'x-a', b'1'), (b'x-a', b'2')])
        for headers in ({'X-A': 'a\r\nb'}, {'X:A': '1'}, {'X-A': 'a\x00'}):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                listener.encoded_headers(headers)

    def test_problem_details(self):
        """RFC 9457: internal text is not shown for a server error."""
        body, media = listener.error_response({'httpErrorFormat': 'problem'}, 500, 'secret path')
        self.assertEqual(media, 'application/problem+json')
        self.assertNotIn('secret', body.decode())
        self.assertEqual(json.loads(listener.error_response({'httpErrorFormat': 'problem'}, 404, 'x')[0]),
                         {'type': 'about:blank', 'title': 'Not Found', 'status': 404, 'detail': 'x'})

    def test_soap_errors_follow_the_request_version(self):
        for media, version in (('text/xml', '1.1'), ('application/soap+xml; charset=utf-8', '1.2')):
            with self.subTest(media):
                body, reply = listener.error_response({'operation': 'service'}, 400, 'x', media)
                self.assertEqual((messages.soap_fault(body)['soapVersion'], reply.split(';')[0]), (version, media.split(';')[0]))


class HostedRequests(unittest.IsolatedAsyncioTestCase):
    async def call(self, method='POST', url='/echo', result=None, activity=None, connection=None, **options):
        seen = []

        async def handle(_, payload):
            seen.append(payload)
            return result(payload) if callable(result) else {'statusCode': 200, 'body': 'ok'} if result is None else result
        config = listener_config({'minimumQtpThreads': 1, 'maximumQtpThreads': 2, **(connection or {})},
                                 {'path': '/echo', 'methods': 'GET,POST', **(activity or {})})
        app = ListenerApp([(None, config)], handle, config, warm_workers=False)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
                return await client.request(method, url, **options), (seen[-1] if seen else None)
        finally:
            app.executor.shutdown(wait=True)

    async def json(self, content, media='application/json', **options):
        return await self.call(content=content, headers={'content-type': media}, **options)

    async def test_json_digits_reach_the_flow_and_the_reply(self):
        response, payload = await self.json(b'{"a":98765432109876543.21}', result=lambda payload: {'statusCode': 200, 'body': payload['body']})
        self.assertEqual(payload['body']['a'], Decimal('98765432109876543.21'))
        self.assertIn('98765432109876543.21', response.text)

    async def test_malformed_json_is_a_client_error(self):
        for content in (b'{', b'NaN', b'{"a":1}x', b'\xff'):
            with self.subTest(content=content):
                self.assertEqual((await self.json(content))[0].status_code, 400)

    async def test_deeply_nested_json_is_a_client_error(self):
        # Was: RecursionError is not caught, so a hostile body is answered with 500 and logged as a server failure.
        self.assertEqual((await self.json(b'[' * 200_000))[0].status_code, 400)

    async def test_an_overflowing_number_is_a_client_error(self):
        # Was: 1e999 is passed to the flow as infinity, unlike the literal Infinity, which is refused with 400.
        self.assertEqual((await self.json(b'{"a":1e999}'))[0].status_code, 400)

    async def test_form_body(self):
        _, payload = await self.json(b'a=1&a=2&b=%C3%A9+x&c=', 'application/x-www-form-urlencoded; charset=UTF-8')
        self.assertEqual(payload['body'], {'a': ['1', '2'], 'b': 'é x', 'c': ''})

    async def test_text_charset(self):
        _, payload = await self.json(b'caf\xe9', 'text/plain; charset=iso-8859-1')
        self.assertEqual(payload['body'], 'café')
        self.assertEqual((await self.json(b'x', 'text/plain; charset=nope'))[0].status_code, 400)

    async def test_compressed_json(self):
        response, payload = await self.call(content=gzip.compress(b'{"a":1}'), headers={'content-type': 'application/json', 'content-encoding': 'gzip'})
        self.assertEqual((response.status_code, payload['body']), (200, {'a': 1}))
        self.assertNotIn('content-encoding', payload['headers'])

    async def test_encoded_slash_stays_in_one_path_value(self):
        _, payload = await self.call(url='/items/a%2Fb', activity={'path': '/items/{id}'})
        self.assertEqual(payload['pathParameters'], {'id': 'a/b'})

    async def test_declared_query_types(self):
        rows = [{'in': 'query', 'name': 'n', 'type': 'integer', 'required': True}]
        response, payload = await self.call(url='/echo?n=5', activity={'requestParameters': rows})
        self.assertEqual(payload['query'], {'n': 5})
        for url in ('/echo', '/echo?n=x', '/echo?n=1&n=2'):
            with self.subTest(url):
                self.assertEqual((await self.call(url=url, activity={'requestParameters': rows}))[0].status_code, 400)

    async def test_declared_decimal_query_value_keeps_every_digit(self):
        # Was: see test_r20_http_contracts; the flow receives 98765432109876544 for this amount.
        rows = [{'in': 'query', 'name': 'n', 'type': 'number'}]
        _, payload = await self.call(url='/echo?n=98765432109876543.21', activity={'requestParameters': rows})
        self.assertEqual(Decimal(str(payload['query']['n'])), Decimal('98765432109876543.21'))

    async def test_wrong_method_lists_the_allowed_ones(self):
        response, _ = await self.call('DELETE')
        self.assertEqual((response.status_code, response.headers['allow']), (405, 'GET, HEAD, OPTIONS, POST'))

    async def test_unknown_path(self):
        self.assertEqual((await self.call(url='/nope'))[0].status_code, 404)

    async def test_unsupported_media_type(self):
        self.assertEqual((await self.json(b'x', 'text/plain', activity={'contentType': 'application/json'}))[0].status_code, 415)

    async def test_body_limit(self):
        response, payload = await self.json(b'"' + b'x' * 50 + b'"', connection={'maxRequestBodyBytes': 20})
        self.assertEqual((response.status_code, payload), (413, None))

    async def test_bodyless_statuses_send_no_body(self):
        for status in (204, 205, 304):
            with self.subTest(status):
                response, _ = await self.call(result={'statusCode': status, 'body': 'x'})
                self.assertEqual((response.status_code, response.content), (status, b''))

    async def test_head_has_the_length_of_get(self):
        response, _ = await self.call('HEAD', result={'statusCode': 200, 'body': 'abc'})
        self.assertEqual((response.headers['content-length'], response.content), ('3', b''))

    async def test_not_acceptable(self):
        response, _ = await self.call(activity={'responseContentTypes': ['application/json']}, headers={'accept': 'text/csv'}, result={'statusCode': 200, 'body': {}})
        self.assertEqual((response.status_code, response.headers['vary']), (406, 'Accept'))

    async def test_file_ranges(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'a.bin')
            path.write_bytes(b'0123456789')
            for value, status, body, content_range in (('bytes=2-4', 206, b'234', 'bytes 2-4/10'), ('bytes=-2', 206, b'89', 'bytes 8-9/10'),
                                                       ('bytes=20-', 416, b'', 'bytes */10'), ('bytes=3-1', 200, b'0123456789', None)):
                with self.subTest(value):
                    response, _ = await self.call('GET', result={'fileName': str(path)}, connection={'fileByteRanges': True}, headers={'range': value})
                    self.assertEqual((response.status_code, response.content, response.headers.get('content-range')), (status, body, content_range))

    async def test_missing_reply_file_is_a_server_error(self):
        response, _ = await self.call(result={'fileName': 'no/such/file'})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('no/such', response.text)

    async def test_soap_service_receives_operation_and_envelope(self):
        response, payload = await self.json((SOAP12 % '<Get/>').encode(), 'application/soap+xml', activity={'operation': 'service'},
                                            result={'statusCode': 200, 'body': SOAP12 % '<Done/>'})
        self.assertEqual((payload['operation'], response.headers['content-type']), ('Get', 'application/soap+xml; charset=utf-8'))
        ElementTree.fromstring(response.content)


if __name__ == '__main__':
    unittest.main()
