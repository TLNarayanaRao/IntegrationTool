"""Values that database drivers, Excel sheets and partners really send."""
import asyncio
import base64
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app import control_totals, data_groups, graphql_connector, http_policy, integration_patterns, security_activities, watermark_state
from app.data_formats import execute_format
from app.integration_toolkit import canonical_bytes
from app.json_exact import dumps_exact, loads_exact
from app.mapper import apply_function
from app.runtime import WorkflowRuntime

SECRET = 'test-signing-secret-0123456789-abcdef'
NAIVE = datetime(2026, 7, 1, 12, 0)


def security(operation, payload, **config):
    return asyncio.run(security_activities.execute(operation, config, payload))


class SignatureTests(unittest.TestCase):
    def test_a_signature_survives_the_json_the_receiver_parses(self):
        for amount in ('19.90', '100.00', '0.00', '1E+2', '1E-9', '19.99', '100', '12345678901234567.890'):
            signed = {'id': 1, 'amount': Decimal(amount)}
            config = {'signatureAlgorithm': 'HMAC-SHA256', 'signingSecret': SECRET}
            signature = security_activities._sign(config, signed)['signature']
            received = loads_exact(dumps_exact(signed))
            self.assertTrue(security_activities._verify({**config, 'signature': signature}, received)['valid'], amount)
            self.assertEqual(canonical_bytes(signed), canonical_bytes(received))

    def test_an_empty_file_is_not_replaced_by_the_payload(self):
        previous, mapped = {'file': 'empty.bin'}, {'contentBase64': '', 'inputMappings': {'contentBase64': '${Read.contentBase64}'}}
        self.assertEqual(security_activities._content(mapped, previous), (b'', 'binary'))
        self.assertEqual(integration_patterns._claim_content(mapped, previous)[:2], (b'', 'binary'))
        self.assertEqual(canonical_bytes(previous, '', mapped=True), (b'', 'binary'))
        # An empty field of the configuration that nobody mapped still means: use the payload.
        self.assertEqual(security_activities._content({'contentBase64': ''}, previous)[1], 'json')
        self.assertEqual(integration_patterns._claim_content({'contentBase64': ''}, previous)[1], 'json')


class DateTests(unittest.TestCase):
    def test_a_timestamp_without_a_zone_is_the_same_as_its_text(self):
        for name, *args in (('convertTimeZone', 'Europe/Berlin'), ('formatDate', 'yyyy-MM-dd HH:mm', 'Europe/Berlin'), ('toEpoch',), ('toUtc',)):
            self.assertEqual(apply_function(name, NAIVE, args), apply_function(name, NAIVE.isoformat(), args), name)
        self.assertEqual(apply_function('convertTimeZone', NAIVE, ['Europe/Berlin']), '2026-07-01T14:00:00+02:00')

    def test_rows_are_ordered_by_a_date_column(self):
        rows = [{'n': 1, 'd': NAIVE}, {'n': 2, 'd': datetime(2026, 7, 1, 11, 59, tzinfo=timezone.utc)}, {'n': 3, 'd': NAIVE.date()}, {'n': 4, 'd': None}]
        self.assertEqual([row['n'] for row in apply_function('orderBy', rows, ['d'])], [3, 2, 1, 4])
        self.assertEqual([apply_function(name, rows, ['d'])['n'] for name in ('minBy', 'maxBy')], [3, 1])

    def test_a_date_is_a_watermark(self):
        self.assertEqual(json.loads(watermark_state._encode(NAIVE)), '2026-07-01T12:00:00')
        self.assertEqual(json.loads(watermark_state._encode({'at': NAIVE, 'id': 7})), {'at': '2026-07-01T12:00:00', 'id': 7})
        with self.assertRaises(watermark_state.WatermarkStateError):
            watermark_state._encode({'x': object()})


class NumberTests(unittest.TestCase):
    def test_indian_and_swiss_amounts(self):
        for text, locale, expected in (('12,34,567.89', 'en-IN', 1234567.89), ('1,23,456', 'en_in', 123456), ('1,234,567.89', 'en-IN', 1234567.89),
                                       ("1'234.50", 'de-CH', 1234.5), ('1\u2019234.50', 'de-CH', 1234.5)):
            self.assertEqual(float(apply_function('parseNumber', text, [None, locale])), expected, text)
        for text, locale in (('12,34,567.89', 'en-US'), ('1,2,345', 'en-IN'), ("1'234", 'en-US')):
            self.assertIsNone(apply_function('parseNumber', text, [None, locale]), text)

    def test_exact_amounts_are_totalled(self):
        self.assertEqual(data_groups.number(Decimal('12345678901234567.89')), Decimal('12345678901234567.89'))
        for wrong in (True, None, Decimal('NaN')):
            with self.assertRaises(ValueError):
                data_groups.number(wrong)

    def test_an_empty_tolerance_is_zero(self):
        for tolerance in (None, '', 0):
            self.assertTrue(control_totals.execute({'records': [{'a': 1}], 'amountPath': 'a', 'expectedTotal': 1, 'tolerance': tolerance})['valid'])

    def test_graphql_variables_as_text_keep_their_digits(self):
        body = graphql_connector.request_body({'query': 'query A { a }', 'variables': '{"amount": 12345678901234567.89}'})
        self.assertEqual(body['variables'], {'amount': Decimal('12345678901234567.89')})


class FileTests(unittest.TestCase):
    def test_a_byte_order_mark_is_not_part_of_the_first_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'orders.csv'
            path.write_bytes('\ufeffid,name\n1,\u00e9\n'.encode('utf-8'))
            for encoding in (None, '', 'UTF-8', 'utf8', 'utf-8-sig'):
                rows = execute_format('flat', 'parse', {'delimiter': ',', 'fields': 'id,name', 'inputSource': 'File', 'filePath': str(path),
                                                        'header': True, 'fileEncoding': encoding}, None)['records']
                self.assertEqual(rows, [{'id': '1', 'name': '\u00e9'}], encoding)


class KeySetTests(unittest.TestCase):
    def verify(self, keys, private, algorithm, kid):
        token = jwt.encode({'sub': 'a'}, private, algorithm=algorithm, headers={'kid': kid})
        client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'keys': keys})))
        config = {'jwtJwksUrl': f'https://keys.example/{time.time_ns()}', 'jwtAlgorithm': algorithm}
        with patch('app.http_transport.client_for', lambda cfg: client):
            key = http_policy.jwks_key(config, token)
        return jwt.decode(token, key, algorithms=[algorithm])['sub']

    def test_keys_of_another_type_are_ignored(self):
        private, curve, other = rsa.generate_private_key(65537, 2048), ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP384R1())
        def public(key, kind, kid):
            item = json.loads(kind.to_jwk(key.public_key()))
            return {**item, 'use': 'sig', **({'kid': kid} if kid else {})}
        keys = [public(curve, jwt.algorithms.ECAlgorithm, 'e'), public(private, jwt.algorithms.RSAAlgorithm, 'r'), public(other, jwt.algorithms.ECAlgorithm, 'p384'),
                public(curve, jwt.algorithms.ECAlgorithm, None), public(private, jwt.algorithms.RSAAlgorithm, None), public(private, jwt.algorithms.RSAAlgorithm, None),
                {'kty': 'RSA', 'kid': 'broken', 'n': '!', 'e': 'AQAB'}, {'kty': 'OKP', 'kid': 'x'}]
        self.assertEqual(self.verify(keys, private, 'RS256', 'r'), 'a')
        self.assertEqual(self.verify(keys, curve, 'ES256', 'e'), 'a')
        with self.assertRaisesRegex(Exception, 'not found'):
            self.verify(keys, private, 'RS256', 'broken')


class SharedCacheTests(unittest.TestCase):
    def test_a_trace_id_does_not_make_a_new_request(self):
        def key(**headers):
            request = httpx.Request('GET', 'https://api.example/a', headers={'accept': 'application/json', **headers})
            return http_policy.shared_cache_request({'sharedHttpCache': True}, request, 'n')
        self.assertEqual(key(traceparent='00-' + '1' * 32 + '-' + '2' * 16 + '-01'), key(traceparent='00-' + '3' * 32 + '-' + '4' * 16 + '-01'))
        self.assertNotEqual(key(), key(accept='text/csv'))


if __name__ == '__main__':
    unittest.main()
