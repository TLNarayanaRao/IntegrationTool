"""Integration toolkit activities: webhook signatures, hashing, schedule windows,
templates, JSON Patch, record queries and OData queries, including error paths.

Everything runs in-process; the OData tests use a local http.server. No test
contacts an external service.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.parse
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app import integration_toolkit as toolkit
from app import odata_connector
from app.faults import MinaFault
from app.json_exact import dumps_exact
from app.models import Activity, Project, TaskDefinition, Transition
from app.raw_python import SUPPORTED, engine_python_files, validate_export_support
from app.runtime import WorkflowRuntime

SECRET = 'test-only-webhook-secret-0001'


def run(operation, config, payload=None, raw_config=None):
    return toolkit.execute(operation, config, payload, raw_config)


class FaultAssertions(unittest.TestCase):
    def fault(self, fault_type, operation, config, payload=None, code=None, raw_config=None):
        with self.assertRaises(MinaFault) as caught:
            run(operation, config, payload, raw_config)
        self.assertEqual(caught.exception.fault_type, fault_type, str(caught.exception))
        if code is not None:
            self.assertEqual(caught.exception.code, code, str(caught.exception))
        return caught.exception


# ------------------------------------------------------------------ webhooks

class WebhookTests(FaultAssertions):
    def signed(self, profile, body='{"id": 1}', timestamp=1_700_000_000, **extra):
        return run('webhook_sign', {'webhookProfile': profile, 'signingSecret': SECRET, 'body': body,
                                    'timestamp': timestamp, 'webhookId': 'msg_1', **extra})

    def verify(self, profile, signed, body=None, now=1_700_000_030, **extra):
        return run('webhook_verify', {'webhookProfile': profile, 'signingSecret': SECRET, 'headers': signed['headers'],
                                      'body': signed['body'] if body is None else body, 'verificationTime': now, **extra})

    def test_every_convention_round_trips(self):
        for profile in ('standard', 'github', 'stripe', 'slack', 'shopify', 'hmac'):
            with self.subTest(profile=profile):
                signed = self.signed(profile)
                result = self.verify(profile, signed)
                self.assertTrue(result['valid'])
                self.assertEqual(result['matchedSecret'], 'current')
                self.assertEqual(result['payload'], {'id': 1})

    def test_published_reference_vectors(self):
        # GitHub's documented example and the Standard Webhooks specification vector.
        github = run('webhook_verify', {'webhookProfile': 'github', 'signingSecret': "It's a Secret to Everybody",
                                        'headers': {'X-Hub-Signature-256': 'sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17'},
                                        'body': 'Hello, World!'})
        self.assertTrue(github['valid'])
        standard = run('webhook_verify', {'webhookProfile': 'standard', 'signingSecret': 'whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw',
                                          'headers': {'webhook-id': 'msg_p5jXN8AQM9LWM0D4loKWxJek',
                                                      'webhook-timestamp': '1614265330',
                                                      'webhook-signature': 'v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE='},
                                          'body': '{"test": 2432232314}', 'verificationTime': 1614265330})
        self.assertTrue(standard['valid'])
        self.assertEqual(standard['payload'], {'test': 2432232314})

    def test_stripe_header_with_several_signatures_and_versions(self):
        content = b'1700000000.{"id": 1}'
        good = hmac.new(SECRET.encode(), content, hashlib.sha256).hexdigest()
        header = f't=1700000000,v0=deadbeef,v1={"0" * 64},v1={good}'
        result = run('webhook_verify', {'webhookProfile': 'stripe', 'signingSecret': SECRET, 'body': '{"id": 1}',
                                        'headers': {'stripe-signature': header}, 'verificationTime': 1700000100})
        self.assertTrue(result['valid'])
        self.assertEqual(result['ageSeconds'], 100)

    def test_tampered_body_is_rejected_or_reported(self):
        signed = self.signed('github')
        error = self.fault('WEBHOOK_SIGNATURE_INVALID', 'webhook_verify',
                           {'webhookProfile': 'github', 'signingSecret': SECRET, 'headers': signed['headers'], 'body': '{"id": 2}'},
                           code='MISMATCH')
        self.assertNotIn(SECRET, str(error) + json.dumps(error.details))
        reported = self.verify('github', signed, body='{"id": 2}', failOnInvalid=False)
        self.assertEqual((reported['valid'], reported['reason']), (False, 'MISMATCH'))

    def test_replay_window(self):
        signed = self.signed('standard')
        self.fault('WEBHOOK_TIMESTAMP_INVALID', 'webhook_verify',
                   {'webhookProfile': 'standard', 'signingSecret': SECRET, 'headers': signed['headers'], 'body': signed['body'],
                    'verificationTime': 1_700_000_301}, code='EXPIRED')
        self.fault('WEBHOOK_TIMESTAMP_INVALID', 'webhook_verify',
                   {'webhookProfile': 'standard', 'signingSecret': SECRET, 'headers': signed['headers'], 'body': signed['body'],
                    'verificationTime': 1_699_999_000}, code='FUTURE')
        self.assertTrue(self.verify('standard', signed, now=1_700_000_301, toleranceSeconds=0)['valid'])
        headers = {key: value for key, value in signed['headers'].items() if key != 'webhook-timestamp'}
        self.fault('WEBHOOK_TIMESTAMP_INVALID', 'webhook_verify',
                   {'webhookProfile': 'standard', 'signingSecret': SECRET, 'headers': headers, 'body': signed['body']},
                   code='MISSING_TIMESTAMP')

    def test_missing_and_malformed_signatures(self):
        self.fault('WEBHOOK_SIGNATURE_INVALID', 'webhook_verify',
                   {'webhookProfile': 'github', 'signingSecret': SECRET, 'headers': {}, 'body': 'x'}, code='MISSING_SIGNATURE')
        self.fault('WEBHOOK_SIGNATURE_INVALID', 'webhook_verify',
                   {'webhookProfile': 'github', 'signingSecret': SECRET, 'headers': {'X-Hub-Signature-256': 'sha256=zz'}, 'body': 'x'},
                   code='MALFORMED_SIGNATURE')
        self.fault('WEBHOOK_SIGNATURE_INVALID', 'webhook_verify',
                   {'webhookProfile': 'standard', 'signingSecret': SECRET, 'body': 'x',
                    'headers': {'webhook-signature': 'v1,AAAA', 'webhook-timestamp': '1'}}, code='MISSING_ID')

    def test_secret_rotation_accepts_the_previous_secret(self):
        old = run('webhook_sign', {'webhookProfile': 'shopify', 'signingSecret': 'previous-webhook-secret-01', 'body': 'x'})
        result = run('webhook_verify', {'webhookProfile': 'shopify', 'signingSecret': SECRET,
                                        'previousSigningSecret': 'previous-webhook-secret-01',
                                        'headers': old['headers'], 'body': 'x'})
        self.assertEqual((result['valid'], result['matchedSecret']), (True, 'previous'))

    def test_listener_request_with_raw_body_and_case_insensitive_headers(self):
        signed = self.signed('slack', body='{"b": 1,  "a": 2}')
        request = {'headers': {key.upper(): value for key, value in signed['headers'].items()},
                   'body': {'a': 2, 'b': 1}, 'rawBody': '{"b": 1,  "a": 2}'}
        result = run('webhook_verify', {'webhookProfile': 'slack', 'signingSecret': SECRET, 'request': request,
                                        'verificationTime': 1_700_000_010})
        self.assertTrue(result['valid'])
        # A parsed body cannot be verified: whitespace and key order are signed.
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_verify',
                   {'webhookProfile': 'slack', 'signingSecret': SECRET, 'request': {**request, 'rawBody': None}},
                   code='RAW_BODY_REQUIRED')

    def test_generic_hmac_header_prefix_and_timestamp(self):
        options = {'signatureHeader': 'X-Partner-Signature', 'hashAlgorithm': 'sha512', 'signatureEncoding': 'base64',
                   'signaturePrefix': 'v2=', 'timestampHeader': 'X-Partner-Time', 'signedContent': 'timestamp.body'}
        signed = self.signed('hmac', **options)
        self.assertTrue(signed['headers']['X-Partner-Signature'].startswith('v2='))
        self.assertEqual(signed['headers']['X-Partner-Time'], '1700000000')
        self.assertTrue(self.verify('hmac', signed, **options)['valid'])
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_sign', {'webhookProfile': 'hmac', 'signingSecret': SECRET,
                                                              'signedContent': 'timestamp.body'}, code='TIMESTAMP_HEADER')
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_sign', {'webhookProfile': 'hmac', 'signingSecret': SECRET,
                                                              'signatureHeader': 'Bad Header'}, code='INVALID_HEADER_NAME')

    def test_secret_rules(self):
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_sign', {'signingSecret': 'short'}, code='SECRET_TOO_SHORT')
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_sign', {}, code='SECRET_MISSING')
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_verify', {'signingSecret': SECRET}, raw_config={'signingSecret': SECRET},
                   code='SECRET_INLINE')
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_verify', {'signingSecret': SECRET},
                   raw_config={'inputMappings': {'signingSecret': '${vars.secret}'}}, code='SECRET_MAPPED')
        self.fault('WEBHOOK_CONFIGURATION', 'webhook_sign', {'webhookProfile': 'nope', 'signingSecret': SECRET},
                   code='INVALID_SETTING')

    def test_object_body_is_signed_as_compact_json_and_standard_id_is_generated(self):
        signed = run('webhook_sign', {'signingSecret': SECRET, 'body': {'total': Decimal('12.50'), 'name': 'Zoë'}})
        self.assertEqual(signed['body'], '{"total":12.50,"name":"Zoë"}')
        self.assertTrue(signed['webhookId'].startswith('msg_'))
        self.assertTrue(signed['headers']['webhook-signature'].startswith('v1,'))


# ------------------------------------------------------------------- hashing

class HashTests(FaultAssertions):
    def test_known_digests_and_encodings(self):
        self.assertEqual(run('hash_payload', {'payload': 'abc'})['digest'],
                         'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
        self.assertEqual(run('hash_payload', {'hashAlgorithm': 'CRC32', 'payload': '123456789'})['digest'], 'cbf43926')
        self.assertEqual(run('hash_payload', {'hashAlgorithm': 'MD5', 'payload': ''})['digest'], 'd41d8cd98f00b204e9800998ecf8427e')
        url = run('hash_payload', {'digestEncoding': 'base64url', 'contentBase64': base64.b64encode(b'abc').decode()})
        self.assertNotIn('=', url['digest'])
        self.assertEqual(url['contentType'], 'binary')

    def test_canonical_json_ignores_key_order_and_keeps_decimals(self):
        first = run('hash_payload', {'payload': {'b': Decimal('1.10'), 'a': [1, 2]}})
        second = run('hash_payload', {'payload': {'a': [1, 2], 'b': Decimal('1.10')}})
        self.assertEqual(first['digest'], second['digest'])
        # 1.10 and the 1.1 a partner parsed from it are the same number; 1.11 is not.
        self.assertEqual(first['digest'], run('hash_payload', {'payload': {'a': [1, 2], 'b': Decimal('1.1')}})['digest'])
        self.assertNotEqual(first['digest'], run('hash_payload', {'payload': {'a': [1, 2], 'b': Decimal('1.11')}})['digest'])

    def test_key_fields_make_an_idempotency_key(self):
        one = run('hash_payload', {'keyFields': 'orderId, customer.id', 'payload': {'orderId': 'A', 'customer': {'id': 7}, 'x': 1}})
        two = run('hash_payload', {'keyFields': 'orderId, customer.id', 'payload': {'orderId': 'A', 'customer': {'id': 7}, 'x': 2}})
        self.assertEqual(one['digest'], two['digest'])
        self.assertEqual(one['contentType'], 'key')
        self.fault('VALIDATION', 'hash_payload', {'keyFields': 'missing', 'payload': {'a': 1}}, code='MISSING_FIELD')
        self.fault('VALIDATION', 'hash_payload', {'keyFields': 'a', 'payload': [1]}, code='NOT_OBJECT')
        self.fault('HASH_CONFIGURATION', 'hash_payload', {'keyFields': 'a..b', 'payload': {'a': 1}}, code='INVALID_PATH')

    def test_expected_digest_comparison(self):
        digest = run('hash_payload', {'payload': 'abc'})['digest']
        self.assertTrue(run('hash_payload', {'payload': 'abc', 'expectedDigest': digest.upper()})['matches'])
        error = self.fault('CHECKSUM_MISMATCH', 'hash_payload', {'payload': 'abd', 'expectedDigest': digest}, code='MISMATCH')
        self.assertIn('actual', error.details)
        self.assertFalse(run('hash_payload', {'payload': 'abd', 'expectedDigest': digest, 'failOnMismatch': False})['matches'])

    def test_invalid_settings_and_content(self):
        self.fault('HASH_CONFIGURATION', 'hash_payload', {'hashAlgorithm': 'SHA-999', 'payload': 'a'})
        self.fault('HASH_CONFIGURATION', 'hash_payload', {'failOnMismatch': 'maybe', 'payload': 'a'})
        self.fault('VALIDATION', 'hash_payload', {'contentBase64': '***'}, code='INVALID_BASE64')


# ---------------------------------------------------------- schedule windows

class ScheduleWindowTests(FaultAssertions):
    def check(self, at, **config):
        return run('schedule_window', {'timezone': 'Europe/London', 'windows': 'Mon-Fri 08:00-18:00', 'at': at, **config})

    def test_open_and_closed_with_next_opening(self):
        open_result = self.check('2026-12-18T10:15:00')
        self.assertTrue(open_result['open'])
        self.assertEqual(open_result['matchedWindow'], 'Mon-Fri 08:00-18:00')
        self.assertEqual(open_result['nextClose'], '2026-12-18T18:00:00+00:00')
        closed = self.check('2026-12-19T10:00:00Z')
        self.assertFalse(closed['open'])
        self.assertEqual(closed['nextOpen'], '2026-12-21T08:00:00+00:00')
        self.assertEqual(closed['secondsUntilOpen'], 46 * 3600)

    def test_holidays_overnight_windows_and_daylight_saving(self):
        holiday = self.check('2026-12-25T10:00:00', holidays='2026-12-25 Christmas Day')
        self.assertEqual((holiday['open'], holiday['holiday']), (False, 'Christmas Day'))
        overnight = self.check('2026-12-19T01:30:00', windows='Fri 22:00-02:00')
        self.assertTrue(overnight['open'])
        self.assertEqual(overnight['dayOfWeek'], 'Saturday')
        # 09:00 New York local time is 14:00 UTC in winter and 13:00 UTC in summer.
        self.assertTrue(run('schedule_window', {'timezone': 'America/New_York', 'windows': 'Daily 09:00-10:00',
                                                'at': '2026-07-01T13:30:00Z'})['open'])
        self.assertFalse(run('schedule_window', {'timezone': 'America/New_York', 'windows': 'Daily 09:00-10:00',
                                                 'at': '2026-01-05T13:30:00Z'})['open'])
        self.assertTrue(self.check(1797588000, windows='Weekdays 00:00-24:00')['open'])

    def test_fault_mode_and_configuration_errors(self):
        error = self.fault('OUTSIDE_SCHEDULE_WINDOW', 'schedule_window',
                           {'windows': 'Mon 09:00-10:00', 'at': '2026-12-19T12:00:00Z', 'outsideAction': 'fault'}, code='CLOSED')
        self.assertTrue(error.details['nextOpen'])
        self.fault('SCHEDULE_CONFIGURATION', 'schedule_window', {'windows': ''}, code='NO_WINDOWS')
        self.fault('SCHEDULE_CONFIGURATION', 'schedule_window', {'windows': 'Funday 09:00-10:00'}, code='INVALID_WINDOW')
        self.fault('SCHEDULE_CONFIGURATION', 'schedule_window', {'windows': 'Mon 25:00-26:00'}, code='INVALID_WINDOW')
        self.fault('SCHEDULE_CONFIGURATION', 'schedule_window', {'windows': 'Mon 09:00-09:00'}, code='INVALID_WINDOW')
        self.fault('SCHEDULE_CONFIGURATION', 'schedule_window', {'windows': 'Mon 09:00-10:00', 'timezone': 'Mars/Base'},
                   code='TIMEZONE')
        self.fault('SCHEDULE_CONFIGURATION', 'schedule_window', {'windows': 'Mon 09:00-10:00', 'holidays': '25/12/2026'},
                   code='INVALID_HOLIDAY')
        self.fault('VALIDATION', 'schedule_window', {'windows': 'Mon 09:00-10:00', 'at': 'yesterday'}, code='INVALID_TIME')


# ------------------------------------------------------------------ templates

class TemplateTests(FaultAssertions):
    def render(self, template, data, **config):
        return run('render_template', {'template': template, 'data': data, **config})

    def test_paths_blocks_and_filters(self):
        data = {'name': 'ada', 'lines': [{'sku': 'A', 'amount': Decimal('2.5')}, {'sku': 'B', 'amount': 3}],
                'vip': True, 'meta': {'code': 'X'}, 'empty': []}
        text = self.render('{{name | upper}}:{{#each lines}}{{@number}}={{sku}}/{{amount | number:2}}{{#unless @last}},{{/unless}}'
                           '{{/each}}|{{#if vip}}VIP{{else}}std{{/if}}|{{#with meta}}{{code}}{{$root.name}}{{/with}}|'
                           '{{#each empty}}x{{else}}none{{/each}}|{{missing | default:"n/a"}}{{! comment }}', data)['text']
        self.assertEqual(text, 'ADA:1=A/2.50,2=B/3.00|VIP|Xada|none|n/a')
        keyed = self.render('{{#each meta}}{{@key}}={{this}}{{/each}}', data)['text']
        self.assertEqual(keyed, 'code=X')

    def test_escaping_modes_and_json_output(self):
        self.assertEqual(self.render('<b>{{v}}</b>{{{v}}}', {'v': '<x&"y">'}, escapeMode='html')['text'],
                         '<b>&lt;x&amp;&quot;y&quot;&gt;</b><x&"y">')
        result = self.render('{"name": "{{name}}", "items": {{items | json}}, "total": {{total}}}',
                             {'name': 'say "hi"\n', 'items': [1, {'a': None}], 'total': Decimal('10.10')}, outputFormat='json')
        self.assertEqual(result['value'], {'name': 'say "hi"\n', 'items': [1, {'a': None}], 'total': 10.1})
        self.assertIn('"total": 10.10}', result['text'])  # decimals are written exactly
        self.fault('TEMPLATE_RENDER', 'render_template', {'template': '{"a": {{a}', 'data': {'a': 1}, 'outputFormat': 'json'},
                   code='INVALID_JSON_OUTPUT')

    def test_syntax_errors_name_the_line(self):
        for template, code in (('{{#each a}}x', 'UNCLOSED_BLOCK'), ('{{/if}}', 'UNBALANCED_BLOCK'),
                               ('line\n{{a | shout}}', 'UNKNOWN_FILTER'), ('{{#loop a}}{{/loop}}', 'UNKNOWN_BLOCK'),
                               ('{{else}}', 'UNEXPECTED_ELSE'), ('{{}}', 'EMPTY_TAG'), ('', 'EMPTY_TEMPLATE'),
                               ('{{a | truncate}}', 'FILTER_ARGUMENT'), ('{{a..b}}', 'INVALID_PATH')):
            with self.subTest(template=template):
                self.fault('TEMPLATE_SYNTAX', 'render_template', {'template': template, 'data': {}}, code=code)
        error = self.fault('TEMPLATE_SYNTAX', 'render_template', {'template': 'a\nb\n{{x | nope}}', 'data': {}})
        self.assertEqual(error.details['line'], 3)

    def test_missing_values_and_render_errors(self):
        self.fault('TEMPLATE_RENDER', 'render_template', {'template': 'Hi {{name}}', 'data': {}}, code='MISSING_VALUE')
        self.assertEqual(self.render('Hi {{name}}!', {}, missingValues='empty')['text'], 'Hi !')
        self.fault('TEMPLATE_RENDER', 'render_template', {'template': '{{#each a}}{{/each}}', 'data': {'a': 5}}, code='NOT_ITERABLE')
        self.fault('TEMPLATE_RENDER', 'render_template', {'template': '{{a | number:2}}', 'data': {'a': 'x'}}, code='NOT_NUMBER')
        self.fault('TEMPLATE_RENDER', 'render_template', {'template': '{{@index}}', 'data': {}}, code='NOT_IN_LOOP')
        self.fault('VALIDATION', 'render_template', {'template': 'x', 'data': '{bad json'}, code='INVALID_JSON')

    def test_templates_cannot_reach_python_objects(self):
        # Paths only read JSON members; attribute-style names are plain keys.
        self.fault('TEMPLATE_RENDER', 'render_template', {'template': '{{name.__class__}}', 'data': {'name': 'x'}},
                   code='MISSING_VALUE')

    def test_loop_limit(self):
        with unittest.mock.patch.object(toolkit, 'MAX_ITERATIONS', 5):
            self.fault('TEMPLATE_RENDER', 'render_template', {'template': '{{#each a}}{{#each a}}.{{/each}}{{/each}}',
                                                             'data': {'a': [1, 2, 3]}}, code='TOO_MANY_ITERATIONS')


# ------------------------------------------------------------------ JSON Patch

class JsonPatchTests(FaultAssertions):
    def test_rfc6902_operations(self):
        document = {'foo': ['bar', 'baz'], 'a': {'b': 1}, 'version': 3}
        patch = [{'op': 'test', 'path': '/version', 'value': 3}, {'op': 'add', 'path': '/foo/1', 'value': 'qux'},
                 {'op': 'remove', 'path': '/foo/0'}, {'op': 'replace', 'path': '/a/b', 'value': Decimal('2.50')},
                 {'op': 'copy', 'from': '/a', 'path': '/c'}, {'op': 'move', 'from': '/c/b', 'path': '/d'},
                 {'op': 'add', 'path': '/foo/-', 'value': 'end'}, {'op': 'add', 'path': '/a~1b', 'value': True}]
        result = run('json_patch', {'patchMode': 'apply', 'document': document, 'patch': patch})
        self.assertEqual(result['document'], {'foo': ['qux', 'baz', 'end'], 'a': {'b': Decimal('2.50')}, 'version': 3,
                                              'c': {}, 'd': Decimal('2.50'), 'a/b': True})
        self.assertEqual(document['foo'], ['bar', 'baz'])  # the input is never modified
        self.assertEqual(result['operationCount'], 8)

    def test_failures_apply_nothing(self):
        document = {'version': 3, 'status': 'new'}
        error = self.fault('JSON_PATCH_TEST_FAILED', 'json_patch', {'document': document, 'patch': [
            {'op': 'replace', 'path': '/status', 'value': 'x'}, {'op': 'test', 'path': '/version', 'value': 2}]})
        self.assertEqual(error.details['index'], 1)
        self.assertEqual(document['status'], 'new')
        # true is not 1 in JSON.
        self.fault('JSON_PATCH_TEST_FAILED', 'json_patch', {'document': {'a': True}, 'patch': [{'op': 'test', 'path': '/a', 'value': 1}]})
        for patch, code in (([{'op': 'remove', 'path': '/missing'}], 'PATH_NOT_FOUND'), ([{'op': 'jump', 'path': '/a'}], 'INVALID_OPERATION'),
                            ([{'op': 'add', 'path': 'a', 'value': 1}], 'INVALID_POINTER'), ([{'op': 'add', 'path': '/a'}], 'MISSING_VALUE'),
                            ([{'op': 'add', 'path': '/list/5', 'value': 1}], 'INVALID_INDEX'), ({'op': 'add'}, 'NOT_ARRAY'),
                            ([{'op': 'move', 'from': '/a', 'path': '/a/b'}], 'INVALID_MOVE')):
            with self.subTest(code=code):
                self.fault('JSON_PATCH_INVALID', 'json_patch', {'document': {'a': {}, 'list': []}, 'patch': patch}, code=code)
        self.fault('JSON_PATCH_INVALID', 'json_patch', {'document': {}}, code='MISSING_PATCH')
        self.fault('JSON_PATCH_INVALID', 'json_patch', {'document': '{bad', 'patch': []}, code='INVALID_JSON')

    def test_merge_patch_rfc7386_example(self):
        document = {'title': 'Goodbye!', 'author': {'givenName': 'John', 'familyName': 'Doe'}, 'tags': ['example', 'sample'], 'content': 'x'}
        patch = {'title': 'Hello!', 'phoneNumber': '+01-123-456-7890', 'author': {'familyName': None}, 'tags': ['example']}
        result = run('json_patch', {'patchMode': 'merge', 'document': document, 'patch': patch})['document']
        self.assertEqual(result, {'title': 'Hello!', 'author': {'givenName': 'John'}, 'tags': ['example'], 'content': 'x',
                                  'phoneNumber': '+01-123-456-7890'})

    def test_diff_round_trips(self):
        cases = [({'a': 1, 'b': [1, 2, 3], 'c': {'d': 'x'}}, {'a': 2, 'b': [1, 5], 'c': {'e': True}, 'f': None}),
                 ([1, [2, 3]], [1, [2, 3, 4], {'x/y': '~'}]), ({'a': 1}, [1]), ({'n': Decimal('1.0')}, {'n': 1})]
        for source, target in cases:
            with self.subTest(source=source):
                result = run('json_patch', {'patchMode': 'diff', 'document': source, 'target': target})
                applied = run('json_patch', {'patchMode': 'apply', 'document': source, 'patch': result['patch']})['document']
                self.assertTrue(toolkit.json_equal(applied, target), (applied, target))
        self.assertEqual(run('json_patch', {'patchMode': 'diff', 'document': {'n': Decimal('1.0')}, 'target': {'n': 1}})['patch'], [])
        self.fault('JSON_PATCH_INVALID', 'json_patch', {'patchMode': 'diff', 'document': {}}, code='MISSING_TARGET')


# ---------------------------------------------------------------- record query

class QueryRecordsTests(FaultAssertions):
    RECORDS = [{'id': 1, 'status': 'shipped', 'amount': '120.50', 'country': 'US', 'tags': ['vip']},
               {'id': 2, 'status': 'open', 'amount': 80, 'country': 'CA'},
               {'id': 3, 'status': 'shipped', 'amount': 300, 'country': 'CA', 'tags': []},
               {'id': 4, 'status': 'shipped', 'country': 'US'},
               {'id': 5, 'status': 'Shipped', 'amount': Decimal('9.99'), 'country': 'MX'}]

    def query(self, **config):
        return run('query_records', {'records': self.RECORDS, **config})

    def ids(self, result):
        return [record['id'] for record in result['records']]

    def test_filters(self):
        self.assertEqual(self.ids(self.query(filter='status = shipped\namount >= 100')), [1, 3])
        self.assertEqual(self.ids(self.query(filter='country in [US, MX]')), [1, 4, 5])
        self.assertEqual(self.ids(self.query(filter='country not in ["US"]')), [2, 3, 5])
        self.assertEqual(self.ids(self.query(filter='amount missing')), [4])
        self.assertEqual(self.ids(self.query(filter='tags notEmpty')), [1])
        self.assertEqual(self.ids(self.query(filter='tags contains vip')), [1])
        self.assertEqual(self.ids(self.query(filter='status startsWith Ship')), [5])
        self.assertEqual(self.ids(self.query(filter='amount < 10\nid = 2', matchMode='any')), [2, 5])
        self.assertEqual(self.ids(self.query(filter='amount != 80')), [1, 3, 4, 5])
        self.assertEqual(self.ids(self.query(filter='id = "3"')), [3])

    def test_sort_distinct_page_and_project(self):
        result = self.query(sortBy='amount desc, id', offset=1, limit=2, selectFields='id, country as nation')
        self.assertEqual(result['records'], [{'id': 1, 'nation': 'US'}, {'id': 2, 'nation': 'CA'}])
        self.assertEqual((result['totalMatched'], result['count']), (5, 2))
        self.assertEqual(self.ids(self.query(sortBy='amount')), [5, 2, 1, 3, 4])  # missing values last
        self.assertEqual(self.ids(self.query(distinctBy='country')), [1, 2, 5])

    def test_group_aggregates_are_exact(self):
        groups = self.query(filter='status = shipped', groupBy='country', aggregates='count, sum(amount), avg(amount), max(amount)')['groups']
        self.assertEqual(groups, [{'country': 'US', 'count': 2, 'sum_amount': 120.5, 'avg_amount': 120.5, 'max_amount': 120.5},
                                  {'country': 'CA', 'count': 1, 'sum_amount': 300, 'avg_amount': 300, 'max_amount': 300}])
        self.assertIs(type(groups[1]['sum_amount']), int)
        # Sums are exact decimals, not binary floating point.
        exact = run('query_records', {'records': [{'v': 0.1}, {'v': 0.2}], 'groupBy': 'k', 'aggregates': 'sum(v)'})['groups']
        self.assertEqual(dumps_exact(exact[0]['sum_v']), '0.3')

    def test_input_is_not_modified_and_errors(self):
        before = json.dumps(self.RECORDS, default=str)
        self.query(filter='id > 1', sortBy='id desc', selectFields='id')
        self.assertEqual(json.dumps(self.RECORDS, default=str), before)
        self.fault('VALIDATION', 'query_records', {'records': {'a': 1}}, code='NOT_ARRAY')
        for config, code in (({'filter': 'status ~ shipped'}, 'INVALID_FILTER'), ({'filter': 'a in'}, 'MISSING_VALUE'),
                             ({'filter': 'a exists 1'}, 'INVALID_FILTER'), ({'sortBy': 'a sideways'}, 'INVALID_SORT'),
                             ({'groupBy': 'a', 'aggregates': 'median(a)'}, 'INVALID_AGGREGATE'), ({'limit': -1}, 'INVALID_SETTING'),
                             ({'selectFields': 'a as 1x'}, 'INVALID_FIELD')):
            with self.subTest(config=config):
                self.fault('QUERY_CONFIGURATION', 'query_records', {'records': [], **config}, code=code)


# ------------------------------------------------------------------ OData

class ODataHandler(BaseHTTPRequestHandler):
    requests: list = []
    PRODUCTS = [{'Id': index, 'Name': f'Product {index}', 'Price': index * 10} for index in range(1, 6)]

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        ODataHandler.requests.append({'path': url.path, 'query': query, 'headers': dict(self.headers)})
        if url.path.endswith('/Broken'):
            return self.reply(400, {'error': {'code': 'BadFilter', 'message': 'The $filter is invalid'}})
        if url.path.endswith('/Elsewhere'):
            return self.reply(200, {'value': [{'Id': 1}], '@odata.nextLink': 'http://other.invalid/odata/Products?page=2'})
        if url.path.endswith('/Legacy'):
            return self.reply(200, {'d': {'results': [{'Id': 1}], '__count': '1'}})
        page = int(query.get('page', '1'))
        body = {'@odata.context': '$metadata#Products', 'value': self.PRODUCTS[(page - 1) * 2:page * 2]}
        if query.get('$count') == 'true' or page > 1:
            body['@odata.count'] = len(self.PRODUCTS)
        if page * 2 < len(self.PRODUCTS):
            body['@odata.nextLink'] = f'/odata/Products?page={page + 1}'
        self.reply(200, body)

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json;odata.metadata=minimal')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ODataServer:
    def __enter__(self):
        ODataHandler.requests = []
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), ODataHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/odata'
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)


class ODataTests(unittest.TestCase):
    def query(self, server, **config):
        return odata_connector.execute('odata_query', {'url': server.url, 'entitySet': 'Products', **config})

    def test_pages_count_and_filter_literals(self):
        with ODataServer() as server:
            result = self.query(server, filter="Name eq {name} and Price gt {price}", select='Id,Name',
                                filterParameters={'name': "O'Brien", 'price': Decimal('9.5')}, includeCount=True,
                                orderBy='Name asc')
            first = ODataHandler.requests[0]['query']
        self.assertEqual(first['$filter'], "Name eq 'O''Brien' and Price gt 9.5")
        self.assertEqual((first['$select'], first['$orderby'], first['$count']), ('Id,Name', 'Name asc', 'true'))
        self.assertEqual([item['Id'] for item in result['records']], [1, 2, 3, 4, 5])
        self.assertEqual((result['count'], result['pages'], result['truncated'], result['nextLink']), (5, 3, False, None))

    def test_limits_stop_paging(self):
        with ODataServer() as server:
            pages = self.query(server, maxPages=2)
            records = self.query(server, maxRecords=3)
            single = self.query(server, followNextLinks=False)
        self.assertEqual((pages['recordCount'], pages['truncated']), (4, True))
        self.assertTrue(pages['nextLink'].endswith('page=3'))
        self.assertEqual((records['recordCount'], records['truncated']), (3, True))
        self.assertEqual((single['pages'], single['truncated']), (1, False))
        self.assertTrue(single['nextLink'].endswith('page=2'))

    def test_errors(self):
        with ODataServer() as server:
            with self.assertRaises(MinaFault) as error:
                odata_connector.execute('odata_query', {'url': server.url, 'entitySet': 'Broken'})
            self.assertEqual((error.exception.fault_type, error.exception.code), ('ODATA_ERROR', 'BadFilter'))
            with self.assertRaises(MinaFault) as error:
                odata_connector.execute('odata_query', {'url': server.url, 'entitySet': 'Elsewhere'})
            self.assertEqual(error.exception.code, 'UNTRUSTED_NEXT_LINK')
            legacy = odata_connector.execute('odata_query', {'url': server.url, 'entitySet': 'Legacy', 'odataVersion': '2.0',
                                                             'includeCount': True})
            self.assertEqual((legacy['records'], legacy['count']), ([{'Id': 1}], 1))
            self.assertEqual(ODataHandler.requests[-1]['query'], {'$inlinecount': 'allpages', '$format': 'json'})
        for config, code in (({'filter': 'Id eq {id}'}, 'MISSING_PARAMETER'), ({'select': 'Id&$top=1'}, 'INVALID_OPTION'),
                             ({'entitySet': '../admin'}, 'INVALID_ENTITY_SET'), ({'url': ''}, 'MISSING_URL'),
                             ({'top': 0}, 'INVALID_SETTING'), ({'filter': 'a eq {x}', 'filterParameters': {'x': {'a': 1}}}, 'INVALID_PARAMETER')):
            with self.subTest(code=code):
                with self.assertRaises(MinaFault) as error:
                    odata_connector.execute('odata_query', {'url': 'http://127.0.0.1:9/odata', 'entitySet': 'Products', **config})
                self.assertEqual((error.exception.fault_type, error.exception.code), ('VALIDATION', code))

    def test_literals(self):
        self.assertEqual(odata_connector.literal([1, 'a', None, True]), "(1,'a',null,true)")
        self.assertEqual(odata_connector.literal(Decimal('1.5'), '2.0'), '1.5m')


# ------------------------------------------------------------------ runtime

def activity(identifier, **config):
    return Activity(id=identifier, type='basic', name=identifier, config=config)


class RuntimeTests(unittest.TestCase):
    def run_task(self, activities, transitions, properties=None):
        task = TaskDefinition(id='t', name='t', kind='starter', activities=activities, transitions=transitions)
        return asyncio.run(WorkflowRuntime().run(task, {}, {}, properties or {}, environment='local'))

    def test_catch_receives_the_typed_webhook_fault(self):
        activities = [Activity(id='start', type='start', name='start', config={}),
                      activity('verify', operation='webhook_verify', webhookProfile='github',
                               signingSecret='${properties.hook.secret}',
                               inputMappings={'headers': '{"X-Hub-Signature-256": "sha256=00"}', 'body': '"x"'}),
                      Activity(id='end', type='end', name='end', config={}),
                      Activity(id='catch', type='catch', name='catch', config={'operation': 'catch', 'catchAll': True}),
                      Activity(id='failed', type='end', name='failed', config={'inputMappings': {'fault': '${catch.type}'}})]
        transitions = [Transition(id='a', source='start', target='verify'), Transition(id='b', source='verify', target='end'),
                       Transition(id='c', source='catch', target='failed')]
        result = self.run_task(activities, transitions, {'hook.secret': SECRET})
        self.assertEqual(result.status, 'completed', result.logs[-3:])
        self.assertEqual(result.output, {'fault': 'WEBHOOK_SIGNATURE_INVALID'})
        self.assertNotIn(SECRET, json.dumps(result.logs, default=str))

    def test_inline_secret_is_refused_by_the_runtime(self):
        activities = [Activity(id='start', type='start', name='start', config={}),
                      activity('sign', operation='webhook_sign', signingSecret=SECRET, inputMappings={'body': '"x"'})]
        result = self.run_task(activities, [Transition(id='a', source='start', target='sign')])
        self.assertEqual(result.status, 'failed')
        self.assertIn('inline secrets are not accepted', json.dumps(result.logs, default=str))
        self.assertNotIn(SECRET, json.dumps(result.logs, default=str))


# ------------------------------------------------------------------ sample and exported engine

SAMPLE = Path(__file__).resolve().parents[2] / 'frontend' / 'public' / 'samples' / 'webhook-order-gateway.json'
TOOLKIT_OPERATIONS = {'webhook_sign', 'webhook_verify', 'hash_payload', 'schedule_window', 'query_records', 'json_patch',
                      'render_template'}


def odata_project(url):
    return {
        'id': 'odata-demo', 'name': 'OData demo', 'active_environment': 'local', 'active_task_id': 'Fetch',
        'properties': {'local': [{'key': 'odata.url', 'value': url, 'data_type': 'string'}]},
        'tasks': [{'id': 'Fetch', 'name': 'Fetch', 'kind': 'starter', 'activities': [
            {'id': 'Start', 'name': 'Start', 'type': 'start', 'config': {}},
            {'id': 'Products', 'name': 'Products', 'type': 'basic',
             'config': {'operation': 'odata_query', 'url': '${properties.odata.url}', 'entitySet': 'Products',
                        'filter': 'Price ge {minimum}', 'includeCount': True, 'maxPages': 10,
                        'inputMappings': {'filterParameters': '{"minimum": 20}'}}},
            {'id': 'End', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {
                'ids': '${activities.Products.output.records}', 'count': '${activities.Products.output.count}',
                'pages': '${activities.Products.output.pages}'}}}],
            'transitions': [{'id': 'a', 'source': 'Start', 'target': 'Products', 'type': 'success'},
                            {'id': 'b', 'source': 'Products', 'target': 'End', 'type': 'success'}]}],
    }


class SampleAndEngineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_sample(self, task_id, initial=None):
        project = Project.model_validate(json.loads(SAMPLE.read_text(encoding='utf-8')))
        task = next(item for item in project.tasks if item.id == task_id)
        values = {item.key: item.value for item in project.properties['local']}
        result = asyncio.run(WorkflowRuntime().run(task, initial or {}, {}, values, project=project, environment='local'))
        self.assertEqual(result.status, 'completed', json.dumps(result.logs[-5:], default=str))
        return result.output

    def export(self, project, name):
        validate_export_support(project)
        directory = self.folder / name
        for file, data in engine_python_files(project, {'local': project['properties']['local']}).items():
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

    def test_sample_is_registered_and_secrets_are_property_bound(self):
        catalog = json.loads((SAMPLE.parent / 'catalog.json').read_text(encoding='utf-8'))
        entry = next(item for item in catalog if item['id'] == 'webhook-order-gateway')
        self.assertEqual(entry['file'], '/samples/webhook-order-gateway.json')
        data = json.loads(SAMPLE.read_text(encoding='utf-8'))
        used = {activity['config'].get('operation') for task in data['tasks'] for activity in task['activities']}
        self.assertLessEqual(TOOLKIT_OPERATIONS, used)
        for task in data['tasks']:
            for activity in task['activities']:
                for field in ('signingSecret', 'previousSigningSecret'):
                    if field in activity['config']:
                        self.assertTrue(activity['config'][field].startswith('${properties.'), activity['id'])
        secret = data['properties']['local'][0]
        self.assertEqual(secret['data_type'], 'password')
        self.assertIn(b'not-for-production', base64.b64decode(secret['value'][len('whsec_'):]))

    def test_sample_tasks_in_run(self):
        self.sample_outputs()

    def sample_outputs(self):
        accepted = self.run_sample('Receive-Signed-Webhook')
        self.assertEqual((accepted['status'], accepted['signatureValid'], accepted['businessHours']), ('accepted', True, True))
        self.assertEqual([line['sku'] for line in accepted['rankedLines']], ['WIDGET-7', 'GADGET-3', 'BOLT-9'])
        self.assertEqual((accepted['order']['status'], accepted['order']['version']), ('accepted', 4))
        self.assertIn('1. WIDGET-7 x 12 = 150.00 EUR', accepted['confirmation'])
        deferred = self.run_sample('Receive-Signed-Webhook', {'receivedAt': '2026-12-19T13:00:00'})
        self.assertEqual((deferred['status'], deferred['nextOpen']), ('deferred', '2026-12-21T08:00:00+00:00'))
        self.assertEqual(deferred['idempotencyKey'], accepted['idempotencyKey'])
        forged = self.run_sample('Detect-Forged-Webhook')
        self.assertEqual((forged['tamperedValid'], forged['tamperedReason'], forged['replayFault']),
                         (False, 'MISMATCH', 'WEBHOOK_TIMESTAMP_INVALID'))
        report = self.run_sample('Summarize-Shipped-Orders')
        self.assertEqual(report['report'][0], {'country': 'DE', 'count': 2, 'sum_total': 1309.15})
        self.assertEqual(dumps_exact(report['report'][0]['sum_total']), '1309.15')
        self.assertEqual(len(report['changes']), 2)
        return accepted, forged, report

    def test_exported_engine_matches_run(self):
        accepted, forged, report = self.sample_outputs()
        directory = self.export(json.loads(SAMPLE.read_text(encoding='utf-8')), 'gateway')
        engine = self.run_engine(directory, 'Receive-Signed-Webhook')
        self.assertEqual(json.loads(dumps_exact(accepted)), engine)
        self.assertEqual(self.run_engine(directory, 'Detect-Forged-Webhook'), json.loads(dumps_exact(forged)))
        self.assertEqual(self.run_engine(directory, 'Summarize-Shipped-Orders'), json.loads(dumps_exact(report)))
        deferred = self.run_engine(directory, 'Receive-Signed-Webhook', {'receivedAt': '2026-12-19T13:00:00'})
        self.assertEqual(deferred['status'], 'deferred')

    def test_odata_in_run_and_exported_engine(self):
        with ODataServer() as server:
            data = odata_project(server.url)
            project = Project.model_validate(data)
            result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, {}, {'odata.url': server.url}, project=project,
                                                       environment='local'))
            self.assertEqual(result.status, 'completed', json.dumps(result.logs[-5:], default=str))
            self.assertEqual(ODataHandler.requests[0]['query']['$filter'], 'Price ge 20')
            engine = self.run_engine(self.export(data, 'odata'), 'Fetch')
        self.assertEqual((result.output['count'], result.output['pages']), (5, 3))
        self.assertEqual(json.loads(dumps_exact(result.output)), engine)

    def test_exported_engine_links_only_the_modules_it_needs(self):
        files = engine_python_files(json.loads(SAMPLE.read_text(encoding='utf-8')),
                                    {'local': json.loads(SAMPLE.read_text(encoding='utf-8'))['properties']['local']})
        names = {Path(name).name for name in files}
        self.assertIn('integration_toolkit.py', names)
        self.assertNotIn('odata_connector.py', names)
        self.assertLessEqual({('basic', op) for op in TOOLKIT_OPERATIONS | {'odata_query'}}, SUPPORTED)


class AIBuildLanguageTests(unittest.TestCase):
    def test_requirements_name_the_toolkit_activities(self):
        from app.ai_language import OPERATION_ACTIVITIES, understand
        from app.ai_understanding_build import EARLY_OPERATIONS, OPERATION_LABELS
        cases = {
            'Receive GitHub webhooks over HTTP, verify the webhook signature, compute a SHA-256 checksum and publish to Kafka topic orders.':
                ['webhook_verify', 'hash'],
            'Every hour query the OData service for products and write them to S3, only during business hours.':
                ['schedule_window', 'odata'],
            'Receive orders over HTTP, render a template for the confirmation, apply a JSON Patch and sign outgoing webhooks to the partner REST API.':
                ['webhook_sign', 'template', 'json_patch'],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                operations = understand(text).get('operations')
                self.assertEqual(sorted(operations), sorted(expected))
                self.assertNotIn('verify_signature', operations)
        for name in ('webhook_verify', 'webhook_sign', 'hash', 'schedule_window', 'template', 'json_patch', 'odata'):
            self.assertIn(name, OPERATION_LABELS)
            self.assertIn(OPERATION_ACTIVITIES[name], SUPPORTED)
        self.assertIn('webhook_verify', EARLY_OPERATIONS)


if __name__ == '__main__':
    unittest.main()
