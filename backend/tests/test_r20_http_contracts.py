"""HTTP contracts by specification: media types, OpenAPI parameters, multipart, cookies, URLs, nonces."""
import base64
import datetime
import random
import ssl
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

import httpx

from app import http_contracts as contracts, http_transport as transport, rest_contract as rest
from app.http_messages import parse_mime_entity
from tests.test_http_activity_e2e import upstream

HTTPFault = transport.HTTPFault


def parameter(location='query', kind='string', name='color', **settings):
    schema = kind if isinstance(kind, dict) else {'type': kind}
    return {'name': name, 'in': location, 'schema': schema, **settings}


def multipart(parts, fields=None, encoding=None, boundary=b'B'):
    raw = b''.join(b'--' + boundary + b'\r\n' + head + b'\r\n\r\n' + content + b'\r\n' for head, content in parts)
    config = {'_restRequestSchemas': {'multipart/form-data': {'type': 'object', 'properties': fields or {}}},
              '_restMultipartEncoding': encoding or {}}
    entity = parse_mime_entity('multipart/form-data; boundary=' + boundary.decode(), raw + b'--' + boundary + b'--\r\n')
    return rest.decode_multipart_form(config, entity)


def part(name, extra=b'', media=b''):
    return b'Content-Disposition: form-data; name="' + name + b'"' + extra + (b'\r\nContent-Type: ' + media if media else b'')


BINARY = {'type': 'string', 'format': 'binary'}


class JsonBodies(unittest.TestCase):
    def test_every_written_digit_is_kept(self):
        self.assertEqual(contracts.parse_json('98765432109876543.21'), Decimal('98765432109876543.21'))

    def test_large_integers_stay_exact(self):
        self.assertEqual(contracts.parse_json('123456789012345678901234567890'), 123456789012345678901234567890)

    def test_non_json_constants_are_refused(self):
        for text in ('NaN', 'Infinity', '[-Infinity]'):
            with self.subTest(text), self.assertRaises(ValueError):
                contracts.parse_json(text)

    def test_a_number_that_overflows_is_not_turned_into_infinity(self):
        # Was: 1e999 becomes float inf, which no later step can write as JSON (RFC 8259 section 6).
        try:
            value = contracts.parse_json('{"x":1e999}')
        except ValueError:
            return
        self.assertNotEqual(value['x'], float('inf'))


class MediaNegotiation(unittest.TestCase):
    """RFC 9110 section 12.5.1."""

    def test_accept_table(self):
        available = ['application/json', 'application/xml', 'text/plain']
        for accept, expected in (
                (None, 'application/json'), ('*/*', 'application/json'), ('text/*', 'text/plain'),
                ('application/xml', 'application/xml'), ('image/png', None),
                ('application/json;q=0.2, application/xml;q=0.9', 'application/xml'),
                ('application/json;q=0, */*;q=0.1', 'application/xml'),
                ('application/*;q=0.5, application/json;q=0.1', 'application/xml'),
                ('APPLICATION/XML', 'application/xml'), ('application/json;Q=0.1, text/plain', 'text/plain'),
                ('*/*;q=0', None), (['text/plain;q=0.3', 'application/xml;q=0.4'], 'application/xml')):
            with self.subTest(accept=accept):
                self.assertEqual(contracts.negotiate_media(available, accept), expected)

    def test_the_most_specific_range_sets_the_quality(self):
        # The example of RFC 9110: text/html;level=1 is preferred over the wildcard ranges.
        accept = 'text/*;q=0.3, text/plain;q=0.7, text/plain;format=flowed, text/plain;format=fixed;q=0.4, */*;q=0.5'
        self.assertEqual(contracts.negotiate_media(['text/plain;format=fixed', 'text/plain;format=flowed'], accept),
                         'text/plain;format=flowed')
        self.assertEqual(contracts.negotiate_media(['text/html', 'image/jpeg'], accept), 'image/jpeg')

    def test_an_invalid_quality_never_wins(self):
        for quality in ('2', '-1', 'high', 'nan'):
            with self.subTest(quality):
                self.assertEqual(contracts.negotiate_media(['a/b', 'c/d'], f'a/b;q={quality}, c/d;q=0.1'), 'c/d')

    def test_nothing_available_is_none(self):
        self.assertIsNone(contracts.negotiate_media([], '*/*'))

    def test_quoted_commas_do_not_split_a_range(self):
        media = 'application/json;profile="a,b"'
        self.assertEqual(contracts.negotiate_media(['text/plain', media], media), media)

    def test_schema_of_the_most_specific_range(self):
        schemas = {'*/*': 'any', 'application/*': 'app', 'application/json': 'json', 'application/json; v=2': 'v2'}
        for media, expected in (('application/json', 'json'), ('application/json; charset=utf-8', 'json'),
                                ('application/json; v=2', 'v2'), ('application/xml', 'app'), ('text/plain', 'any')):
            with self.subTest(media):
                self.assertEqual(contracts.media_schema(schemas, media)[1], expected)

    def test_no_declared_range(self):
        self.assertEqual(contracts.media_schema({'text/plain': 1}, 'application/json'), (None, None))

    def test_structured_suffixes(self):
        for media, family in (('application/problem+json', 'json'), ('application/soap+xml; charset=utf-8', 'xml'),
                              ('TEXT/XML', 'xml'), ('application/jsonlines', ''), ('', '')):
            with self.subTest(media):
                self.assertEqual(contracts.media_family(media), family)

    def test_listener_media_types_must_be_concrete(self):
        for value in ('*/*', 'application/*', 'json', 'a/b\r\nX: y', 5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                contracts.listener_media_types({'k': [value]}, 'k')

    def test_listener_media_types_are_unique_without_case(self):
        self.assertEqual(contracts.listener_media_types({'k': ['Text/Plain', 'text/plain', 'a/b']}, 'k'), ['Text/Plain', 'a/b'])

    def test_text_charset(self):
        from app.text_safety import text_bytes
        for media, data in (('text/plain; charset="ISO-8859-1"', b'"\xe9"'), ('text/csv', b'"\xc3\xa9"'),
                            ('application/json; charset=latin1', b'"\\u00e9"')):  # JSON is UTF-8 whatever the parameter says
            with self.subTest(media):
                self.assertEqual(text_bytes('"\u00e9"', media), data)

    def test_status_ranges_of_responses(self):
        config = {'_restResponseSchemas': {'200': 'exact', '2XX': 'range', 'default': 'other'}}
        for status, expected in ((200, 'exact'), (201, 'range'), (404, 'other')):
            with self.subTest(status):
                self.assertEqual(contracts.response_schema(config, status), expected)

    def test_no_negotiation_without_a_body(self):
        config = {'responseContentTypes': ['a/b']}
        self.assertEqual([contracts.negotiates_hosted_response(config, code) for code in (200, 204, 205, 404)],
                         [True, False, False, False])


class ContractDocuments(unittest.TestCase):
    def test_yaml_words_and_dates_stay_text(self):
        value = contracts.load_document('a: no\nb: 2024-01-02\nc: true\n200: ok\n')
        self.assertEqual(value, {'a': 'no', 'b': '2024-01-02', 'c': True, '200': 'ok'})

    def test_unsafe_yaml_is_refused(self):
        for text, message in (('a: &x 1\nb: *x', 'aliases'), ('a: 1\na: 2', 'Duplicate'), ('a: [', 'Invalid YAML'),
                              ('1: a\n"1": b', 'Duplicate')):
            with self.subTest(text), self.assertRaisesRegex(ValueError, message):
                contracts.load_document(text)

    def test_nesting_is_bounded(self):
        value = '[' * 200 + ']' * 200
        with self.assertRaisesRegex(ValueError, 'complexity'):
            contracts.load_document(value)

    def test_input_objects_are_not_shared(self):
        source = {'a': {'b': 1}}
        contracts.load_document(source)['a']['b'] = 2
        self.assertEqual(source['a']['b'], 1)

    def test_supplied_references_are_bundled_including_cycles(self):
        node = {'node': {'type': 'object', 'properties': {'next': {'$ref': '#/node'}}}}
        result = contracts.bundle_document({'a': {'$ref': 'types.json#/node'}},
                                           {'openApiBaseUrl': 'https://api.test/root.json',
                                            'openApiReferenceDocuments': {'https://api.test/types.json': node}})
        name = result['a']['$ref'].rsplit('/', 1)[1]
        self.assertEqual(result['x-mina-refs'][name]['properties']['next']['$ref'], result['a']['$ref'])

    def test_unlisted_remote_references_are_never_fetched(self):
        for reference in ('https://evil.test/a.json', 'http://api.test/a.json', 'file:///etc/passwd'):
            with self.subTest(reference), self.assertRaisesRegex(ValueError, 'explicitly allowed'):
                contracts.bundle_document({'$ref': reference}, {'openApiBaseUrl': 'https://api.test/x'})

    def test_escaped_pointer_tokens(self):
        document = {'x/y': {'~z': 7}}
        result = contracts.bundle_document({'$ref': 'https://a.test/d#/x~1y/~0z'},
                                           {'openApiReferenceDocuments': {'https://a.test/d': document}})
        self.assertEqual(list(result['x-mina-refs'].values()), [7])


def spec(operation, **root):
    return {'openapi': '3.0.3', 'paths': {'/o/{id}': {'post': {'operationId': 'op', 'responses': {'200': {'description': ''}},
                                                               **operation}}}, **root}


class Operations(unittest.TestCase):
    def configure(self, document, **config):
        return rest.operation_config({'openApiDocument': document, 'operationId': 'op', 'operation': 'receiver', **config})

    def test_operation_parameters_override_path_parameters(self):
        document = spec({'parameters': [{'name': 'x-Trace', 'in': 'header', 'schema': {'type': 'integer'}}]})
        document['paths']['/o/{id}']['parameters'] = [{'name': 'X-TRACE', 'in': 'header', 'schema': {'type': 'string'}},
                                                      {'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}]
        found = {item['name']: item['schema']['type'] for item in self.configure(document)['_restParameters']}
        self.assertEqual(found, {'x-Trace': 'integer', 'id': 'string'})

    def test_openapi_30_nullable_and_exclusive_bounds(self):
        document = spec({'requestBody': {'content': {'application/json': {'schema': {'type': 'object', 'properties': {
            'a': {'type': 'integer', 'nullable': True}, 'b': {'type': 'integer', 'minimum': 1, 'exclusiveMinimum': True}}}}}}})
        schema = self.configure(document)['requestSchema']
        self.assertEqual(contracts.schema_errors({'a': None, 'b': 2}, schema), [])
        self.assertTrue(contracts.schema_errors({'b': 1}, schema))

    def test_operation_id_must_be_unique(self):
        document = spec({})
        document['paths']['/other'] = {'get': {'operationId': 'op', 'responses': {}}}
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            self.configure(document)

    def test_only_openapi_3_and_swagger_2(self):
        with self.assertRaisesRegex(ValueError, 'OpenAPI 3 or Swagger 2'):
            self.configure({'swagger': '1.2', 'paths': {}})

    def test_reference_cycles_are_refused(self):
        document = spec({'requestBody': {'$ref': '#/components/requestBodies/A'}},
                        components={'requestBodies': {'A': {'$ref': '#/components/requestBodies/A'}}})
        with self.assertRaisesRegex(ValueError, 'acyclic'):
            self.configure(document)

    def test_server_variables_and_base_url(self):
        document = spec({}, servers=[{'url': 'https://{host}/v1/', 'variables': {'host': {'default': 'api.test'}}}])
        self.assertEqual(self.configure(document, operation='invoke')['url'], 'https://api.test/v1/o/{id}')
        self.assertEqual(self.configure(document, operation='invoke', baseUrl='http://x')['url'], 'http://x/o/{id}')
        self.assertEqual(self.configure(document)['basePath'], '/v1/')

    def test_swagger_2_collection_formats(self):
        document = {'swagger': '2.0', 'host': 'h.test', 'basePath': '/b', 'schemes': ['http'], 'paths': {'/o': {'get': {
            'operationId': 'op', 'responses': {}, 'parameters': [
                {'name': name, 'in': 'query', 'type': 'array', 'items': {'type': 'integer'}, 'collectionFormat': name}
                for name in ('csv', 'ssv', 'tsv', 'pipes', 'multi')]}}}}
        config = self.configure(document, operation='invoke')
        self.assertEqual(config['url'], 'http://h.test/b/o')
        wire = {'csv': '1,2', 'ssv': '1 2', 'tsv': '1\t2', 'pipes': '1|2', 'multi': ['1', '2']}
        for item in config['_restParameters']:
            with self.subTest(item['name']):
                self.assertEqual(rest.parameter_value(item, wire), [1, 2])

    def test_success_codes_come_from_the_contract(self):
        self.assertEqual(self.configure(spec({'responses': {'201': {}, '404': {}}}))['successStatusCodes'], '201')
        self.assertEqual(self.configure(spec({'responses': {'2XX': {}}}))['successStatusCodes'], '200-299')
        self.assertEqual(self.configure(spec({}), successStatusCodes='409')['successStatusCodes'], '409')

    def test_callback_targets_must_be_allowed(self):
        for url in ('http://cb.test/x', 'https://other.test/x', 'https://u:p@cb.test/x', 'https://cb.test/x#f', ''):
            with self.subTest(url), self.assertRaisesRegex(ValueError, 'Callback URL'):
                self.configure(spec({}), callbackDelivery=True, callbackUrl=url, callbackAllowedOrigins='https://cb.test')


class ParameterStyles(unittest.TestCase):
    """OpenAPI 3 style examples: array blue,black,brown and object R=100,G=200,B=150."""
    ARRAY = {'type': 'array', 'items': {'type': 'string'}}
    OBJECT = {'type': 'object', 'properties': {key: {'type': 'integer'} for key in 'RGB'}}
    COLORS, RGB = ['blue', 'black', 'brown'], {'R': 100, 'G': 200, 'B': 150}

    CASES = (('path', 'matrix', False, 'array', ';color=blue,black,brown'),
             ('path', 'matrix', True, 'array', ';color=blue;color=black;color=brown'),
             ('path', 'matrix', True, 'object', ';R=100;G=200;B=150'),
             ('path', 'label', True, 'array', '.blue.black.brown'), ('path', 'label', False, 'array', '.blue,black,brown'),
             ('path', 'label', True, 'object', '.R=100.G=200.B=150'), ('path', 'label', False, 'object', '.R,100,G,200,B,150'),
             ('path', 'simple', False, 'array', 'blue,black,brown'), ('path', 'simple', False, 'object', 'R,100,G,200,B,150'),
             ('path', 'simple', True, 'object', 'R=100,G=200,B=150'), ('query', 'form', False, 'array', 'blue,black,brown'),
             ('query', 'form', False, 'object', 'R,100,G,200,B,150'),
             ('query', 'spaceDelimited', False, 'array', 'blue black brown'),
             ('query', 'pipeDelimited', False, 'array', 'blue|black|brown'))

    def sample(self, location, style, explode, shape):
        schema, value = (self.ARRAY, self.COLORS) if shape == 'array' else (self.OBJECT, self.RGB)
        return parameter(location, schema, style=style, explode=explode), value

    def test_documented_wire_forms_are_written(self):
        for *settings, wire in self.CASES:
            with self.subTest(settings=settings):
                item, value = self.sample(*settings)
                self.assertEqual(rest.serialize_parameter(item, value), wire)

    def test_documented_wire_forms_are_read(self):
        for *settings, wire in self.CASES:
            with self.subTest(settings=settings):
                item, value = self.sample(*settings)
                self.assertEqual(rest.parameter_value(item, {'color': wire}), value)

    def test_matrix_object_without_explode_is_written(self):
        item, value = self.sample('path', 'matrix', False, 'object')
        self.assertEqual(rest.serialize_parameter(item, value), ';color=R,100,G,200,B,150')

    def test_matrix_object_without_explode_is_read(self):
        # Was: the "color=" prefix is not removed, so every valid value is refused (OpenAPI 3 style examples).
        item, value = self.sample('path', 'matrix', False, 'object')
        self.assertEqual(rest.parameter_value(item, {'color': ';color=R,100,G,200,B,150'}), value)

    def test_label_removes_only_its_own_dot(self):
        # Was: lstrip('.') also removes the dots of the value; {.color} of ".x" is "..x" (RFC 6570 section 3.2.5).
        self.assertEqual(rest.parameter_value(parameter('path', style='label'), {'color': '..x'}), '.x')

    def test_exploded_query_values_repeat(self):
        item, value = self.sample('query', 'form', True, 'array')
        self.assertEqual(rest.wire_parameters({'_restParameters': [item]}, 'query', {'color': value}), {'color': value})
        self.assertEqual(rest.parameter_value(item, {'color': 'blue'}), ['blue'])

    def test_exploded_query_object_uses_its_property_names(self):
        item, value = self.sample('query', 'form', True, 'object')
        self.assertEqual(rest.wire_parameters({'_restParameters': [item]}, 'query', {'color': value, 'z': 1}),
                         {'R': '100', 'G': '200', 'B': '150', 'z': 1})
        self.assertEqual(rest.parameter_value(item, {'R': '100', 'G': '200', 'B': '150', 'z': '1'}), value)

    def test_deep_object(self):
        item, value = self.sample('query', 'deepObject', True, 'object')
        wire = rest.wire_parameters({'_restParameters': [item]}, 'query', {'color': value})
        self.assertEqual(wire, {'color[R]': '100', 'color[G]': '200', 'color[B]': '150'})
        self.assertEqual(rest.parameter_value(item, wire), value)

    def test_repeated_scalar_is_refused(self):
        with self.assertRaises(ValueError):
            rest.parameter_value(parameter(), {'color': ['a', 'b']})

    def test_reserved_query_characters(self):
        self.assertEqual(rest.encode_reserved_query([('a b', 'x/y?z&%20#'), ('n', 'x/y')], {'a b'}), 'a+b=x/y?z%26%20%23&n=x%2Fy')


class ParameterTypes(unittest.TestCase):
    def read(self, kind, text):
        return rest.parameter_value(parameter(kind=kind), {'color': text})

    def test_integers(self):
        self.assertEqual(self.read('integer', '-12'), -12)
        self.assertEqual(self.read('integer', '123456789012345678901'), 123456789012345678901)
        for text in ('1.0', '1e3', '', '+1', '1_0', ' 1', '0x1', 'true'):
            with self.subTest(text), self.assertRaises(ValueError):
                self.read('integer', text)

    def test_booleans(self):
        self.assertIs(self.read('boolean', 'true'), True)
        self.assertIs(self.read('boolean', 'false'), False)
        for text in ('1', 'yes', ''):
            with self.subTest(text), self.assertRaises(ValueError):
                self.read('boolean', text)

    def test_numbers(self):
        for text, value in (('1.5', 1.5), ('-2', -2), ('1e3', 1000)):
            with self.subTest(text):
                self.assertEqual(self.read('number', text), value)
        for text in ('nan', 'inf', '-Infinity', 'x', ''):
            with self.subTest(text), self.assertRaises(ValueError):
                self.read('number', text)

    def test_numbers_use_the_json_grammar(self):
        # Was: Python's float() also takes digit separators and spaces, so "1_000" is accepted as 1000.
        for text in ('1_000', ' 5 '):
            with self.subTest(text), self.assertRaises(ValueError):
                self.read('number', text)

    def test_digits_of_other_scripts_are_not_numbers(self):
        # Was: \d and int() take any Unicode digit; the wire form is ASCII digits.
        with self.assertRaises(ValueError):
            self.read('integer', '\u0661')

    def test_a_decimal_parameter_keeps_every_digit(self):
        # Was: rounded through float to 98765432109876544; the same amount in a JSON body is exact.
        self.assertEqual(Decimal(str(self.read('number', '98765432109876543.21'))), Decimal('98765432109876543.21'))

    def test_a_decimal_form_field_keeps_every_digit(self):
        # Was: same float rounding for application/x-www-form-urlencoded fields.
        config = {'requestSchema': {'type': 'object', 'properties': {'amount': {'type': 'number'}}}}
        body = rest.typed_form_body(config, {'amount': '98765432109876543.21'}, 'application/x-www-form-urlencoded')
        self.assertEqual(Decimal(str(body['amount'])), Decimal('98765432109876543.21'))

    def test_form_fields_take_their_contract_types(self):
        config = {'requestSchema': {'properties': {'n': {'type': 'integer'}, 'on': {'type': 'boolean'},
                                                   'tags': {'type': 'array', 'items': {'$ref': '#/definitions/id'}}},
                                    'definitions': {'id': {'type': 'integer'}}}}
        body = rest.typed_form_body(config, {'n': '3', 'on': 'true', 'tags': '7', 'other': '1'},
                                    'application/x-www-form-urlencoded; charset=utf-8')
        self.assertEqual(body, {'n': 3, 'on': True, 'tags': [7], 'other': '1'})
        with self.assertRaisesRegex(ValueError, 'repeated'):
            rest.typed_form_body(config, {'n': ['1', '2']}, 'application/x-www-form-urlencoded')


class ParameterValidation(unittest.TestCase):
    def validate(self, item, *, path=None, query=None, headers=None, body=None, **config):
        return rest.validate_parameters({'_restParameters': [item], **config}, path or {}, query or {}, headers or {}, body)

    def test_required_and_schema_errors_name_the_parameter(self):
        item = parameter(kind={'type': 'integer', 'maximum': 5}, required=True)
        self.assertEqual(self.validate(item), ['query parameter color is required'])
        self.assertEqual(self.validate(item, query={'color': '9'}), ['query parameter color violates its schema'])
        self.assertEqual(self.validate(item, query={'color': 'x'}), ['query parameter color has an invalid value'])
        self.assertEqual(self.validate(item, query={'color': '5'}), [])

    def test_header_names_ignore_case(self):
        self.assertEqual(self.validate(parameter('header', name='X-Id', required=True), headers={'x-ID': '1'}), [])

    def test_required_body(self):
        self.assertEqual(self.validate(parameter(), _requiredBody=True), ['Request body is required'])
        self.assertEqual(self.validate(parameter(), _requiredBody=True, body=0), [])

    def test_optional_parameters_may_be_absent(self):
        self.assertEqual(self.validate(parameter()), [])

    def test_cookie_parameter(self):
        item = parameter('cookie', 'integer', name='n', required=True)
        self.assertEqual(self.validate(item, headers={'Cookie': 'a=b; n=5'}), [])
        self.assertEqual(self.validate(item, headers={'cookie': ['a=b', 'n=5']}), [])

    def test_a_cookie_named_like_an_attribute_does_not_hide_the_others(self):
        # Was: SimpleCookie parses Set-Cookie attributes, so a cookie called "path" discards the whole header.
        # In a Cookie header every pair is a cookie (RFC 6265 sections 4.2.2 and 5.4).
        item = parameter('cookie', name='session', required=True)
        self.assertEqual(self.validate(item, headers={'cookie': 'path=/x; session=abc'}), [])

    def test_an_unusual_cookie_value_does_not_hide_the_others(self):
        # Was: browsers send values such as {"a":1} from other scripts; the wanted cookie after it is lost.
        item = parameter('cookie', name='session', required=True)
        self.assertEqual(self.validate(item, headers={'cookie': 'prefs={"a":1}; session=abc'}), [])

    def test_listener_declarations(self):
        rows = rest.listener_parameters({'requestParameters': [{'in': 'path', 'name': 'id', 'type': 'integer'},
                                                               {'in': 'header', 'name': 'X-A', 'type': 'string'}]}, ['id'])
        self.assertEqual([(row['name'], row['required']) for row in rows], [('id', True), ('X-A', False)])

    def test_listener_declaration_faults(self):
        good = {'in': 'header', 'name': 'X-A', 'type': 'string'}
        for rows, message in (([good, {**good, 'name': 'x-a'}], 'already declared'), ([{**good, 'name': 'Accept'}], 'media types'),
                              ([{**good, 'in': 'path'}], 'Invalid path'), ([{**good, 'type': 'object'}], 'supported'),
                              ([{**good, 'in': 'cookie'}], 'supported'), (['x'], 'object'), ('x', '100'), ([good] * 101, '100')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                rest.listener_parameters({'requestParameters': rows}, [])


class ContractSecurity(unittest.TestCase):
    def config(self, requirement, schemes, **config):
        document = spec({'security': requirement}, components={'securitySchemes': schemes})
        result = rest.operation_config({'openApiDocument': document, 'operationId': 'op', 'operation': 'receiver', **config})
        result['_restSecurityAlternatives'] = rest.compatible_security(result)
        return result

    KEY = {'k': {'type': 'apiKey', 'in': 'cookie', 'name': 'session'}}

    def allowed(self, config, headers=None, query=None, claims=None):
        try:
            rest.authorize_contract(config, headers or {}, query or {}, claims or {}, False)
        except HTTPFault as error:
            self.assertEqual(error.status, 403)
            return False
        return True

    def test_api_key_locations(self):
        for location, good, bad in (('header', {'headers': {'session': 's3'}}, {'headers': {'session': 'x'}}),
                                    ('query', {'query': {'session': 's3'}}, {'query': {'session': ['s3', 's3']}}),
                                    ('cookie', {'headers': {'cookie': 'session=s3'}}, {'headers': {}})):
            config = self.config([{'k': []}], {'k': {**self.KEY['k'], 'in': location}}, openApiApiKeySecrets={'k': 's3'})
            with self.subTest(location):
                self.assertTrue(self.allowed(config, **good))
                self.assertFalse(self.allowed(config, **bad))

    def test_api_key_cookie_beside_a_cookie_named_path(self):
        # Was: same SimpleCookie problem as cookie parameters; a caller with the correct key gets 403.
        config = self.config([{'k': []}], self.KEY, openApiApiKeySecrets={'k': 's3'})
        self.assertTrue(self.allowed(config, headers={'cookie': 'path=/x; session=s3'}))

    def test_scopes(self):
        config = self.config([{'o': ['read', 'write']}], {'o': {'type': 'oauth2'}}, authentication='jwt')
        for claims, expected in (({'scope': 'write read x'}, True), ({'scp': ['read', 'write']}, True), ({'scope': 'read'}, False),
                                 ({'scope': 5}, False), ({'scp': ['read', 1]}, False)):
            with self.subTest(claims=claims):
                self.assertEqual(self.allowed(config, claims=claims), expected)

    def test_an_empty_requirement_allows_anonymous_calls(self):
        self.assertTrue(self.allowed(self.config([{}, {'k': []}], self.KEY, openApiApiKeySecrets={'k': 's'})))

    def test_unenforceable_requirements_are_a_configuration_error(self):
        with self.assertRaisesRegex(ValueError, 'cannot enforce'):
            self.config([{'k': []}], self.KEY)
        with self.assertRaisesRegex(ValueError, 'Invalid OpenAPI security requirement'):
            self.config([{'missing': []}], self.KEY)


class MultipartForms(unittest.TestCase):
    """RFC 7578."""

    def test_fields_and_files(self):
        body = multipart([(part(b'n'), b'5'), (part(b'f', b'; filename="a.bin"', b'application/octet-stream'), b'\x00\xff')],
                         {'n': {'type': 'integer'}, 'f': BINARY})
        self.assertEqual(body, {'n': 5, 'f': base64.b64encode(b'\x00\xff').decode()})

    def test_empty_field(self):
        self.assertEqual(multipart([(part(b'a'), b'')]), {'a': ''})

    def test_binary_content_is_never_changed(self):
        source = random.Random(5)
        for _ in range(200):
            data = bytes(source.choice(b'\r\n-B\x00\xff\x85 a:\t\x0c') for _ in range(source.randrange(60)))
            if b'\r\n--B' in b'\r\n' + data:
                continue
            body = multipart([(part(b'f', media=b'application/octet-stream'), data)], {'f': BINARY})
            self.assertEqual(base64.b64decode(body['f']), data)

    def test_content_larger_than_the_parser_buffer(self):
        data = random.Random(1).randbytes(200_000)
        body = multipart([(part(b'f', media=b'application/octet-stream'), data)], {'f': BINARY}, boundary=b'Bxxyyzz')
        self.assertEqual(base64.b64decode(body['f']), data)

    def test_field_names_in_utf_8(self):
        self.assertEqual(multipart([(part('Straße'.encode()), b'1')]), {'Straße': '1'})

    def test_field_charset(self):
        self.assertEqual(multipart([(part(b'a', media=b'text/plain; charset=iso-8859-1'), b'caf\xe9')]), {'a': 'café'})

    def test_json_part_keeps_every_digit(self):
        body = multipart([(part(b'a', media=b'application/json'), b'{"x":98765432109876543.21}')])
        self.assertEqual(body['a']['x'], Decimal('98765432109876543.21'))

    def test_repeated_fields(self):
        parts = [(part(b'a'), b'1'), (part(b'a'), b'2')]
        self.assertEqual(multipart(parts, {'a': {'type': 'array', 'items': {'type': 'integer'}}}), {'a': [1, 2]})
        with self.assertRaisesRegex(ValueError, 'repeated'):
            multipart(parts)

    def test_an_uploaded_email_file_is_a_file(self):
        # Was: an .eml file (message/rfc822) is parsed as a nested message and the upload is refused.
        content = b'Subject: x\r\n\r\nhi'
        body = multipart([(part(b'f', b'; filename="a.eml"', b'message/rfc822'), content)], {'f': BINARY})
        self.assertEqual(base64.b64decode(body['f']), content)

    def test_faults(self):
        for parts, encoding, message in (
                ([], {}, 'at least one'), ([(b'Content-Disposition: attachment; name="a"', b'1')], {}, 'Invalid multipart'),
                ([(b'Content-Disposition: form-data', b'1')], {}, 'Invalid multipart'),
                ([(part(b'a', media=b'text/csv'), b'1')], {'a': {'contentType': 'image/png, image/*'}}, 'content type')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                multipart(parts, encoding=encoding)

    def test_declared_part_headers(self):
        encoding = {'a': {'headers': {'X-Rate': {'required': True, 'schema': {'type': 'integer', 'maximum': 9}}}}}
        self.assertEqual(multipart([(part(b'a') + b'\r\nx-rate: 5', b'1')], encoding=encoding), {'a': '1'})
        for header, message in ((b'', 'required'), (b'\r\nX-Rate: 10', 'violates'), (b'\r\nX-Rate: 1\r\nX-Rate: 2', 'Duplicate')):
            with self.subTest(header), self.assertRaisesRegex(ValueError, message):
                multipart([(part(b'a') + header, b'1')], encoding=encoding)

    def test_written_forms_are_read_back(self):
        schema = {'type': 'object', 'properties': {'f': BINARY, 'on': {'type': 'boolean'}, 'o': {'type': 'object'},
                                                   'l': {'type': 'array', 'items': {'type': 'integer'}}}}
        config = {'_restRequestSchemas': {'multipart/form-data': schema}, '_restMultipartEncoding': {}}
        body = {'f': base64.b64encode(b'\r\n\x00').decode(), 'on': True, 'o': {'é': 1}, 'l': [1, 2]}
        raw, media = rest.multipart_form_bytes(config, body, 10_000)
        self.assertEqual(rest.decode_multipart_form(config, parse_mime_entity(media, raw)), body)

    def test_written_form_limits(self):
        config = {'_restRequestSchemas': {'multipart/form-data': {}}}
        for body, message in (({'a': 'x' * 11}, 'limits'), ({}, 'at least one'), ([], 'object'), ({'a': [1] * 257}, 'limits')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                rest.multipart_form_bytes(config, body, 10 if body == {'a': 'x' * 11} else 10_000)


class OutboundRequests(unittest.TestCase):
    def send(self, response=None, **config):
        seen = []

        def reply(request):
            seen.append(request)
            return response or httpx.Response(200, json={})
        with upstream(reply):
            result = transport.request({'url': 'http://p.test/o', **config})
        return seen[-1], result

    def test_null_header_and_path_values_are_left_out(self):
        request, _ = self.send(headers={'X-A': None, 'X-B': True})
        self.assertNotIn('x-a', request.headers)
        self.assertEqual(request.headers['x-b'], 'true')

    def test_a_null_query_value_is_not_sent_as_none(self):
        # Was: a mapped null of a declared OpenAPI parameter reaches the provider as the text "None".
        document = {'openapi': '3.0.3', 'paths': {'/o': {'get': {'operationId': 'g', 'responses': {'200': {'description': ''}},
                    'parameters': [parameter(name='a'), parameter(name='b')]}}}}
        request, _ = self.send(url='', baseUrl='http://p.test', openApiDocument=document, operationId='g', query={'a': None, 'b': 'x'})
        self.assertNotIn('None', request.url.query.decode())
        self.assertIn('b=x', request.url.query.decode())

    def test_path_values_cannot_add_segments(self):
        request, _ = self.send(url='http://p.test/o/{id}', pathParameters={'id': 'a/b?c#d'})
        self.assertEqual(request.url.raw_path, b'/o/a%2Fb%3Fc%23d')

    def test_header_injection_is_refused(self):
        for headers in ({'X-A': 'a\r\nX-B: 1'}, {'X-A': ['ok', 'a\nb']}, {'X-A\r\nX': '1'}):
            with self.subTest(headers=headers), self.assertRaises(HTTPFault) as raised:
                self.send(headers=headers)
            self.assertEqual(raised.exception.fault_type, 'HTTP_CONFIGURATION')

    def test_form_body(self):
        request, _ = self.send(method='POST', bodyType='form', body={'a': [1, True], 'b': 'ä&', 'c': None})
        self.assertEqual(request.content, b'a=1&a=true&b=%C3%A4%26&c=')

    def test_response_charset(self):
        response = httpx.Response(200, content='café'.encode('latin1'), headers={'content-type': 'text/plain; charset=ISO-8859-1'})
        self.assertEqual(self.send(response)[1]['body'], 'café')

    def test_invalid_json_response_is_a_bad_response(self):
        with self.assertRaises(HTTPFault) as raised:
            self.send(httpx.Response(200, content=b'{', headers={'content-type': 'application/json'}))
        self.assertEqual((raised.exception.fault_type, raised.exception.status), ('HTTP_BAD_RESPONSE', 502))

    def test_deeply_nested_json_response_is_a_bad_response(self):
        # Was: RecursionError leaves the activity instead of the HTTP_BAD_RESPONSE fault a Catch can select.
        with self.assertRaises(HTTPFault):
            self.send(httpx.Response(200, content=b'[' * 200_000, headers={'content-type': 'application/json'}))

    def test_problem_json_response_is_parsed(self):
        response = httpx.Response(200, content=b'\xef\xbb\xbf{"a":1}', headers={'content-type': 'application/problem+json'})
        self.assertEqual(self.send(response)[1]['body'], {'a': 1})


class TransportSettings(unittest.TestCase):
    def test_success_ranges(self):
        for value, expected in ((None, [(200, 299)]), ('', [(200, 299)]), (204, [(204, 204)]), ('200, 404', [(200, 200), (404, 404)]),
                                ('200 - 299,409', [(200, 299), (409, 409)]), ('599-599', [(599, 599)])):
            with self.subTest(value=value):
                self.assertEqual(transport.success_status_ranges(value), expected)

    def test_invalid_success_ranges(self):
        for value in ('2xx', '99', '600', '300-200', '200,,201', '200-', '-1', 'ok', '2000'):
            with self.subTest(value), self.assertRaises(HTTPFault) as raised:
                transport.success_status_ranges(value)
            self.assertEqual(raised.exception.fault_type, 'HTTP_CONFIGURATION')

    def test_url_host_and_port(self):
        self.assertEqual(transport.split_http_url('http://[::1]:8080/x').port, 8080)
        for url in ('http://[::1', 'http://h:99999/', 'http://h:abc/', 'http://h:-1/'):
            with self.subTest(url), self.assertRaises(HTTPFault):
                transport.split_http_url(url)

    def test_secure_url(self):
        self.assertEqual(transport.secure_url('https://h/x?y=1', {'confidentiality': True}), 'https://h/x?y=1')
        for url, config in (('ftp://h/', {}), ('http://u:p@h/', {}), ('http://h/#f', {}), ('/x', {}), ('http:///x', {}),
                            ('http://h/', {'confidentiality': 'true'}), ('http://h/', {'authentication': 'Certificate'})):
            with self.subTest(url=url, config=config), self.assertRaises(HTTPFault):
                transport.secure_url(url, config)

    def test_number_settings(self):
        self.assertEqual(transport.number({'a': '2.5'}, 'a', 1), 2.5)
        self.assertEqual(transport.number({'a': ''}, 'a', 7), 7)
        for value in ('x', 'nan', 'inf', -1, 11, []):
            with self.subTest(value=value), self.assertRaisesRegex(HTTPFault, '^a must be'):
                transport.number({'a': value}, 'a', 1, 0, 10)


class CertificateFolders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        cls.der, cls.keys = [], []
        now = datetime.datetime.now(datetime.timezone.utc)
        for name in ('one', 'two'):
            key = ec.generate_private_key(ec.SECP256R1())
            subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
            certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
                           .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(1))
                           .not_valid_after(now + datetime.timedelta(9))
                           .add_extension(x509.BasicConstraints(True, None), True).sign(key, hashes.SHA256()))
            cls.der.append(certificate.public_bytes(serialization.Encoding.DER))
            cls.keys.append(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        cls.pem = [ssl.DER_cert_to_PEM_cert(item).encode() for item in cls.der]

    def load(self, files):
        with tempfile.TemporaryDirectory() as folder:
            for name, content in files.items():
                Path(folder, name).write_bytes(content)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            transport.load_certificate_folder(context, folder)
            return len(context.get_ca_certs())

    def test_pem_der_and_bundles(self):
        self.assertEqual(self.load({'a.PEM': self.pem[0], 'b.der': self.der[1], 'readme.txt': b'x'}), 2)
        self.assertEqual(self.load({'chain.crt': 'Größe\n'.encode() + self.pem[0] + b'\n' + self.pem[1]}), 2)
        self.assertEqual(self.load({'a.cer': self.der[0]}), 1)

    def test_a_private_key_is_never_a_trust_anchor(self):
        with self.assertRaisesRegex(HTTPFault, r'Cannot load trusted certificate file: a\.pem$'):
            self.load({'a.pem': self.pem[0] + self.keys[0]})

    def test_unusable_folders(self):
        for files, message in (({}, 'contains no'), ({'a.txt': b'x'}, 'contains no'), ({'a.der': b'x'}, 'a.der'), ({'a.pem': b''}, 'a.pem')):
            with self.subTest(files=files), self.assertRaisesRegex(HTTPFault, message):
                self.load(files)

    def test_missing_folder(self):
        with self.assertRaisesRegex(HTTPFault, 'does not exist'):
            transport.certificate_files('no/such/folder')


class Nonces(unittest.TestCase):
    def setUp(self):
        self.identity = f'identity-{id(self)}-{self._testMethodName}'

    def test_a_nonce_is_accepted_once_per_identity(self):
        transport.claim_once({}, self.identity, 'n' * 16, 60)
        with self.assertRaises(HTTPFault):
            transport.claim_once({}, self.identity, 'n' * 16, 60)
        transport.claim_once({}, self.identity + '2', 'n' * 16, 60)

    def test_an_expired_nonce_can_be_used_again(self):
        transport.claim_once({}, self.identity, 'n' * 16, -1)
        transport.claim_once({}, self.identity, 'n' * 16, 60)

    def test_simultaneous_claims_have_one_winner(self):
        barrier, wins = threading.Barrier(16), []

        def claim():
            barrier.wait(10)
            try:
                transport.claim_once({}, self.identity, 'n' * 16, 60)
                wins.append(1)
            except HTTPFault:
                pass
        threads = [threading.Thread(target=claim) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(wins), 1)


if __name__ == '__main__':
    unittest.main()
