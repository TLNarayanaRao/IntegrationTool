"""Integration toolkit: calendars, templates, JSON Patch, record queries, digests and webhook signatures."""
import base64
import copy
import json
import unittest
from decimal import Decimal

from app import integration_toolkit as toolkit
from app.faults import MinaFault


class ToolkitCase(unittest.TestCase):
    def assertFault(self, code, call, *args, **kwargs):
        with self.assertRaises(MinaFault) as raised:
            call(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)
        return raised.exception


class Windows(ToolkitCase):
    def window(self, at, windows='Mon-Fri 08:00-18:00', **config):
        return toolkit.schedule_window({'windows': windows, 'at': at, **config})

    def test_edges_of_a_window(self):
        """2026-01-05 is a Monday. The start belongs to the window, the end does not."""
        for at, expected in (('2026-01-05T07:59:59Z', False), ('2026-01-05T08:00:00Z', True), ('2026-01-05T17:59:59Z', True),
                             ('2026-01-05T18:00:00Z', False), ('2026-01-10T12:00:00Z', False)):
            with self.subTest(at):
                self.assertIs(self.window(at)['open'], expected)

    def test_next_opening_skips_the_weekend(self):
        result = self.window('2026-01-09T18:00:00Z')
        self.assertEqual((result['nextOpen'], result['secondsUntilOpen']), ('2026-01-12T08:00:00+00:00', 62 * 3600))

    def test_overnight_window_belongs_to_the_day_it_starts(self):
        for at, expected in (('2026-01-09T23:00:00Z', True), ('2026-01-10T01:59:00Z', True), ('2026-01-10T02:00:00Z', False),
                             ('2026-01-09T01:00:00Z', False)):
            with self.subTest(at):
                self.assertIs(self.window(at, 'Fri 22:00-02:00')['open'], expected)

    def test_a_holiday_closes_its_day(self):
        result = self.window('2026-01-05T10:00:00Z', holidays='2026-01-05 New year')
        self.assertEqual((result['open'], result['nextOpen']), (False, '2026-01-06T08:00:00+00:00'))
        self.assertIsNotNone(result['holiday'])

    def test_epoch_seconds(self):
        self.assertEqual(self.window(1767607200)['at'], '2026-01-05T10:00:00+00:00')

    def test_day_names(self):
        for text, days in (('Mon-Fri', {0, 1, 2, 3, 4}), ('Fri-Mon', {4, 5, 6, 0}), ('Weekends', {5, 6}), ('Daily', set(range(7))),
                           ('mon,WED', {0, 2}), ('Sunday', {6})):
            with self.subTest(text):
                self.assertEqual(toolkit.parse_windows(f'{text} 08:00-18:00')[0][0], days)

    def test_invalid_windows(self):
        for text in ('', 'Mon 8-9', 'Mon 08:00-08:00', 'Mon 25:00-26:00', 'Mon 08:60-09:00', 'Xyz 08:00-09:00', 'Mon 24:00-25:00'):
            with self.subTest(text), self.assertRaises(MinaFault) as raised:
                toolkit.parse_windows(text)
            self.assertEqual(raised.exception.fault_type, 'SCHEDULE_CONFIGURATION')

    def test_epoch_milliseconds_are_a_clear_fault(self):
        # Was: Date.now() of a JavaScript sender raises OSError (Windows) or ValueError (Linux), not INVALID_TIME.
        self.assertFault('INVALID_TIME', self.window, 1767607200000)

    def test_times_the_calendar_cannot_hold_are_a_clear_fault(self):
        # Was: raw OverflowError.
        for at in ('99999999999999999999', '9999-12-31T00:00:00Z', '0001-01-01T00:00:00Z'):
            with self.subTest(at):
                self.assertFault('INVALID_TIME', self.window, at)

    def test_a_window_that_never_closes_has_no_next_close(self):
        # Was: the search limit of 400 days is reported as a real closing time.
        self.assertIsNone(self.window('2026-01-05T10:00:00Z', 'Daily 00:00-24:00')['nextClose'])

    def test_comments(self):
        self.assertEqual(len(toolkit.parse_windows('# office\nMon 08:00-09:00 # support')), 1)

    def test_a_window_comment_may_contain_separators(self):
        # Was: the text is split at ";" before the comment is removed, so "support" is read as a window.
        self.assertEqual(len(toolkit.parse_windows('Mon-Fri 08:00-18:00 # office; support')), 1)

    def test_a_holiday_comment_may_contain_separators(self):
        # Was: same for "," in the holiday list.
        self.assertEqual(len(toolkit.parse_holidays('2024-12-25 Christmas # office, closed')), 1)

    def test_holiday_dates_must_exist(self):
        for text in ('2026-02-30', '25.12.2026', 'Christmas'):
            with self.subTest(text):
                self.assertFault('INVALID_HOLIDAY', toolkit.parse_holidays, text)


class Templates(ToolkitCase):
    def render(self, template, data, **config):
        return toolkit.render_template({'template': template, 'data': data, **config}, None)['text']

    def test_filters(self):
        for template, value, expected in (('{{n|upper}}', 'aß', 'ASS'), ('{{n|trim}}', ' a ', 'a'), ('{{n|number:2}}', 5, '5.00'),
                                          ('{{n|number:2}}', '1.5', '1.50'), ('{{n}}', True, 'true'),
                                          ('{{n}}', Decimal('98765432109876543.21'), '98765432109876543.21'), ('{{n|default:"x"}}', '', 'x')):
            with self.subTest(template):
                self.assertEqual(self.render(template, {'n': value}), expected)

    def test_blocks(self):
        template = '{{#each a}}{{@index}}:{{b}}{{#if c}}!{{else}}?{{/if}};{{/each}}{{#unless z}}none{{/unless}}'
        self.assertEqual(self.render(template, {'a': [{'b': 1, 'c': 1}, {'b': 2, 'c': 0}], 'z': False}), '0:1!;1:2?;none')

    def test_syntax_faults_name_the_line(self):
        for template in ('a\n{{#if x}}', 'a\n{{/if}}', 'a\n{{#loop x}}{{/loop}}', 'a\n{{x|nope}}', 'a\n{{}}', 'a\n{{else}}'):
            with self.subTest(template), self.assertRaises(MinaFault) as raised:
                toolkit.compile_template(template)
            self.assertEqual((raised.exception.fault_type, raised.exception.details.get('line')), ('TEMPLATE_SYNTAX', 2))

    def test_json_output_is_escaped_and_exact(self):
        result = toolkit.render_template({'template': '{"a":"{{a}}","b":{{b}}}', 'data': {'a': 'x"\\\n', 'b': Decimal('98765432109876543.21')},
                                          'outputFormat': 'json'}, None)
        self.assertEqual(result['value'], {'a': 'x"\\\n', 'b': Decimal('98765432109876543.21')})

    def test_missing_value(self):
        self.assertFault('MISSING_VALUE', self.render, '{{a.b}}', {'a': {}})
        self.assertEqual(self.render('{{a.b|default:"-"}}', {}), '-')

    def test_a_default_after_another_filter_covers_a_missing_value(self):
        # Was: null gives N/A but a field that is not there raises MISSING_VALUE, although a default is written.
        self.assertEqual(self.render('{{n|upper|default:"N/A"}}', {'n': None}), 'N/A')
        self.assertEqual(self.render('{{n|upper|default:"N/A"}}', {}), 'N/A')

    def test_a_default_sees_the_filtered_text(self):
        # Was: default looks at the value before trim, so blank text stays empty.
        self.assertEqual(self.render('{{n|trim|default:"N/A"}}', {'n': '  '}), 'N/A')

    def test_number_filter_of_a_long_amount(self):
        # Was: more than 28 digits exceeds the default Decimal context and is reported as "not numeric".
        self.assertEqual(self.render('{{n|number:2}}', {'n': Decimal('123456789012345678901234567.5')}), '123456789012345678901234567.50')

    def test_number_filter_of_text(self):
        self.assertFault('NOT_NUMBER', self.render, '{{n|number:2}}', {'n': 'x'})


class Patches(ToolkitCase):
    def test_rfc_6902_examples(self):
        """RFC 6902 appendix A."""
        for name, document, patch, expected in (
                ('A.1', {'foo': 'bar'}, [{'op': 'add', 'path': '/baz', 'value': 'qux'}], {'baz': 'qux', 'foo': 'bar'}),
                ('A.2', {'foo': ['bar', 'baz']}, [{'op': 'add', 'path': '/foo/1', 'value': 'qux'}], {'foo': ['bar', 'qux', 'baz']}),
                ('A.3', {'baz': 1, 'foo': 2}, [{'op': 'remove', 'path': '/baz'}], {'foo': 2}),
                ('A.4', {'foo': [1, 2, 3]}, [{'op': 'remove', 'path': '/foo/1'}], {'foo': [1, 3]}),
                ('A.5', {'baz': 1}, [{'op': 'replace', 'path': '/baz', 'value': 2}], {'baz': 2}),
                ('A.6', {'foo': {'bar': 1, 'waldo': 2}, 'qux': {'corge': 3}}, [{'op': 'move', 'from': '/foo/waldo', 'path': '/qux/thud'}],
                 {'foo': {'bar': 1}, 'qux': {'corge': 3, 'thud': 2}}),
                ('A.7', {'foo': [1, 2, 3, 4]}, [{'op': 'move', 'from': '/foo/1', 'path': '/foo/3'}], {'foo': [1, 3, 4, 2]}),
                ('A.11', {'foo': 1}, [{'op': 'add', 'path': '/baz', 'value': 2, 'xyz': 3}], {'foo': 1, 'baz': 2}),
                ('A.14', {'/': 9, '~1': 10}, [{'op': 'test', 'path': '/~01', 'value': 10}], {'/': 9, '~1': 10}),
                ('A.16', {'foo': ['bar']}, [{'op': 'add', 'path': '/foo/-', 'value': ['abc']}], {'foo': ['bar', ['abc']]}),
                ('root', {'a': 1}, [{'op': 'replace', 'path': '', 'value': [1]}], [1]),
                ('empty key', {'': 1}, [{'op': 'replace', 'path': '/', 'value': 2}], {'': 2}),
                ('copy', {'a': {'b': 1}}, [{'op': 'copy', 'from': '/a', 'path': '/c'}, {'op': 'add', 'path': '/c/b', 'value': 2}],
                 {'a': {'b': 1}, 'c': {'b': 2}})):
            with self.subTest(name):
                source = copy.deepcopy(document)
                self.assertEqual(toolkit.apply_patch(source, patch), expected)
                self.assertEqual(source, document)

    def test_faults(self):
        for patch, code in (([{'op': 'add', 'path': '/a/b/c', 'value': 1}], 'PATH_NOT_FOUND'), ([{'op': 'remove', 'path': '/x'}], 'PATH_NOT_FOUND'),
                            ([{'op': 'replace', 'path': '/x', 'value': 1}], 'PATH_NOT_FOUND'), ([{'op': 'add', 'path': '/l/01', 'value': 1}], 'INVALID_INDEX'),
                            ([{'op': 'add', 'path': '/l/3', 'value': 1}], 'INVALID_INDEX'), ([{'op': 'remove', 'path': '/l/-'}], 'INVALID_INDEX'),
                            ([{'op': 'add', 'path': 'a', 'value': 1}], 'INVALID_POINTER'), ([{'op': 'add', 'path': '/~2', 'value': 1}], 'INVALID_POINTER'),
                            ([{'op': 'add', 'path': '/a'}], 'MISSING_VALUE'), ({}, 'NOT_ARRAY'), ([1], 'INVALID_OPERATION'),
                            ([{'op': 'test', 'path': '/l', 'value': [1]}], 'TEST_FAILED')):
            with self.subTest(patch=patch):
                self.assertFault(code, toolkit.apply_patch, {'l': [1, 2]}, patch)

    def test_moving_into_its_own_child(self):
        with self.assertRaises(MinaFault):
            toolkit.apply_patch({'a': {'b': {}}}, [{'op': 'move', 'from': '/a', 'path': '/a/b/c'}])

    def test_test_compares_by_json_type(self):
        """RFC 6902 section 4.6: numbers by value, but 1 is not true and not "1"."""
        toolkit.apply_patch({'a': 1}, [{'op': 'test', 'path': '/a', 'value': 1.0}])
        for value in (True, '1', None):
            with self.subTest(value=value):
                self.assertFault('TEST_FAILED', toolkit.apply_patch, {'a': 1}, [{'op': 'test', 'path': '/a', 'value': value}])

    def test_a_huge_array_index_is_a_clear_fault(self):
        # Was: int() of more than 4300 digits raises a plain ValueError.
        self.assertFault('INVALID_INDEX', toolkit.apply_patch, [1], [{'op': 'remove', 'path': '/' + '9' * 5000}])

    def test_deeply_nested_json_text_is_a_clear_fault(self):
        # Was: RecursionError instead of INVALID_JSON.
        self.assertFault('INVALID_JSON', toolkit.json_patch, {'document': '[' * 200_000, 'patch': []}, None)

    def test_rfc_7386_table(self):
        """RFC 7386 appendix A."""
        for original, patch, expected in (
                ({'a': 'b'}, {'a': 'c'}, {'a': 'c'}), ({'a': 'b'}, {'b': 'c'}, {'a': 'b', 'b': 'c'}), ({'a': 'b'}, {'a': None}, {}),
                ({'a': 'b', 'b': 'c'}, {'a': None}, {'b': 'c'}), ({'a': ['b']}, {'a': 'c'}, {'a': 'c'}), ({'a': 'c'}, {'a': ['b']}, {'a': ['b']}),
                ({'a': {'b': 'c'}}, {'a': {'b': 'd', 'c': None}}, {'a': {'b': 'd'}}), ({'a': [{'b': 'c'}]}, {'a': [1]}, {'a': [1]}),
                (['a', 'b'], ['c', 'd'], ['c', 'd']), ({'a': 'b'}, ['c'], ['c']), ({'a': 'foo'}, None, None), ({'a': 'foo'}, 'bar', 'bar'),
                ({'e': None}, {'a': 1}, {'e': None, 'a': 1}), ([1, 2], {'a': 'b', 'c': None}, {'a': 'b'}),
                ({}, {'a': {'bb': {'ccc': None}}}, {'a': {'bb': {}}})):
            with self.subTest(original=original, patch=patch):
                self.assertEqual(toolkit.merge_patch(original, patch), expected)

    def test_a_difference_can_be_applied(self):
        for source, target in (({'a': [1, 2, 3], 'b/c': 1, '~': 2}, {'a': [3], '~': {'x': None}, 'n': []}), ([1, [2]], [[2], 1, 5]),
                               ({'a': 1}, [1]), ({'a': 1}, {'a': True}), ({'a': None}, {})):
            with self.subTest(source=source):
                self.assertEqual(json.dumps(toolkit.apply_patch(source, toolkit.diff(source, target)), sort_keys=True),
                                 json.dumps(target, sort_keys=True))

    def test_equal_numbers_are_no_difference(self):
        self.assertEqual(toolkit.diff({'a': 1, 'b': Decimal('2.50')}, {'a': 1.0, 'b': 2.5}), [])


class Records(ToolkitCase):
    ROWS = [{'id': 1, 'state': 'open', 'amount': 10, 'tags': ['a', 'b']}, {'id': 2, 'state': 'Open', 'amount': '9.5'},
            {'id': 3, 'state': 'closed', 'amount': None, 'tags': []}, {'id': 4, 'amount': 100, 'address': {'city': 'A b'}}]

    def ids(self, **config):
        return [row['id'] for row in toolkit.query_records({'records': self.ROWS, **config}, None)['records']]

    def test_filters(self):
        for text, expected in (('state = open', [1]), ('amount >= 10', [1, 4]), ('amount < 10', [2]), ('state exists', [1, 2, 3]), ('state missing', [4]),
                               ('state in [open, closed]', [1, 3]), ('state not in [open]', [2, 3, 4]), ('tags contains b', [1]),
                               ('tags isEmpty', [2, 3, 4]), ('tags notEmpty', [1]), ('address.city = "A b"', [4]), ('amount = null', [3]),
                               ('state startsWith cl', [3]), ('state != open', [2, 3, 4]), ('amount = 9.50', [2]), ('# comment\n\nid > 3', [4])):
            with self.subTest(text):
                self.assertEqual(self.ids(filter=text), expected)

    def test_match_mode(self):
        text = 'id = 1\namount = 100'
        self.assertEqual((self.ids(filter=text), self.ids(filter=text, matchMode='any')), ([], [1, 4]))

    def test_quoted_list_items_keep_their_commas(self):
        for text in ('["A, B","C, D"]', "['A, B','C, D']"):
            with self.subTest(text):
                self.assertEqual(toolkit.parse_filters('x in ' + text)[0][2], ['A, B', 'C, D'])

    def test_quoted_list_items_after_a_space(self):
        # Was: with a space after the comma, as JSON is usually written, the second item becomes two broken ones.
        self.assertEqual(toolkit.parse_filters('x in ["A, B", "C, D"]')[0][2], ['A, B', 'C, D'])

    def test_invalid_filters(self):
        for text in ('state', 'state =', 'state exists x', 'order id = 5', 'a..b = 1', 'state in'):
            with self.subTest(text), self.assertRaises(MinaFault) as raised:
                toolkit.parse_filters(text)
            self.assertEqual(raised.exception.fault_type, 'QUERY_CONFIGURATION')

    def test_sorting_is_numeric_stable_and_puts_missing_values_last(self):
        self.assertEqual(self.ids(sortBy='amount'), [2, 1, 4, 3])
        self.assertEqual(self.ids(sortBy='amount desc'), [4, 1, 2, 3])
        rows = [{'id': n, 'k': n % 2} for n in range(6)]
        self.assertEqual([row['id'] for row in toolkit.query_records({'records': rows, 'sortBy': 'k desc'}, None)['records']], [1, 3, 5, 0, 2, 4])

    def test_paging(self):
        result = toolkit.query_records({'records': self.ROWS, 'offset': 1, 'limit': 2}, None)
        self.assertEqual(([row['id'] for row in result['records']], result['count'], result['totalMatched']), ([2, 3], 2, 4))

    def test_projection(self):
        result = toolkit.query_records({'records': self.ROWS[3:], 'selectFields': 'id, address.city as town, state'}, None)
        self.assertEqual(result['records'], [{'id': 4, 'town': 'A b', 'state': None}])

    def test_aggregates_are_decimal(self):
        rows = [{'a': 0.1}, {'a': 0.2}, {'a': 'x'}, {}]
        group = toolkit.query_records({'records': rows, 'groupBy': 'z', 'aggregates': 'count,sum(a),avg(a),min(a),max(a)'}, None)['groups']
        self.assertEqual(group, [{'z': None, 'count': 4, 'sum_a': 0.3, 'avg_a': 0.15, 'min_a': 0.1, 'max_a': 0.2}])

    def test_long_amounts_sum_without_rounding(self):
        rows = [{'a': Decimal('98765432109876543.21')}, {'a': Decimal('0.01')}]
        group = toolkit.query_records({'records': rows, 'groupBy': 'z', 'aggregates': 'sum(a)'}, None)['groups'][0]
        self.assertEqual(Decimal(str(group['sum_a'])), Decimal('98765432109876543.22'))

    def test_equal_numbers_are_one_group(self):
        # Was: groups use the written form, while filters and JSON Patch treat 10, 10.0 and 10.00 as equal.
        rows = [{'a': 10}, {'a': 10.0}, {'a': Decimal('10.00')}]
        self.assertEqual(toolkit.query_records({'records': rows, 'groupBy': 'a'}, None)['groupCount'], 1)

    def test_equal_numbers_are_not_distinct(self):
        # Was: same comparison for distinctBy.
        self.assertEqual(toolkit.query_records({'records': [{'a': 10}, {'a': 10.0}], 'distinctBy': 'a'}, None)['count'], 1)

    def test_true_and_one_are_distinct(self):
        self.assertEqual(toolkit.query_records({'records': [{'a': 1}, {'a': True}, {'a': '1'}], 'distinctBy': 'a'}, None)['count'], 3)

    def test_invalid_sort_and_aggregates(self):
        self.assertFault('INVALID_SORT', toolkit.parse_sort, 'a up')
        for text in ('sum', 'median(a)', 'sum(a'):
            with self.subTest(text):
                self.assertFault('INVALID_AGGREGATE', toolkit.parse_aggregates, text)

    def test_records_must_be_a_list(self):
        self.assertFault('NOT_ARRAY', toolkit.query_records, {'records': {'a': 1}}, None)


class Digests(ToolkitCase):
    def digest(self, payload='abc', **config):
        return toolkit.hash_payload({'payload': payload, **config}, None)

    def test_known_digests_of_abc(self):
        """FIPS 180-4, RFC 1321 and the CRC-32 check value."""
        for algorithm, payload, expected in (
                ('SHA-256', 'abc', 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'), ('MD5', 'abc', '900150983cd24fb0d6963f7d28e17f72'),
                ('SHA-1', 'abc', 'a9993e364706816aba3e25717850c26c9cd0d89d'), ('CRC32', '123456789', 'cbf43926'),
                ('SHA3-256', 'abc', '3a985da74fe225b2045c172d6bd390bd855f086e3e9d525b46bfe24511431532')):
            with self.subTest(algorithm):
                self.assertEqual(self.digest(payload, hashAlgorithm=algorithm)['digest'], expected)

    def test_key_order_does_not_change_the_digest(self):
        self.assertEqual(self.digest({'a': 1, 'b': 'é'})['digest'], self.digest({'b': 'é', 'a': 1})['digest'])

    def test_key_fields(self):
        one, two = ({'id': 7, 'at': at} for at in (1, 2))
        self.assertEqual(self.digest(one, keyFields='id')['digest'], self.digest(two, keyFields='id')['digest'])
        self.assertNotEqual(self.digest(one)['digest'], self.digest(two)['digest'])
        self.assertFault('MISSING_FIELD', self.digest, one, keyFields='nope')

    def test_expected_digest(self):
        upper = 'BA7816BF 8F01CFEA 414140DE 5DAE2223 B00361A3 96177A9C B410FF61 F20015AD'
        self.assertIs(self.digest(expectedDigest=upper)['matches'], True)
        self.assertIs(self.digest(expectedDigest='00', failOnMismatch=False)['matches'], False)
        self.assertFault('MISMATCH', self.digest, expectedDigest='00')


class Webhooks(ToolkitCase):
    SECRET = 'It\'s a Secret to Everybody'

    def verify(self, profile, headers, body, secret=SECRET, **config):
        return toolkit.webhook_verify({'webhookProfile': profile, 'signingSecret': secret, 'headers': headers, 'body': body, **config}, None)

    def test_github_documentation_example(self):
        signature = 'sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17'
        self.assertTrue(self.verify('github', {'X-Hub-Signature-256': signature}, 'Hello, World!')['valid'])
        self.assertFault('MISMATCH', self.verify, 'github', {'X-Hub-Signature-256': signature}, 'Hello, World')

    def test_standard_webhooks_example(self):
        """The published test vector of the Standard Webhooks specification."""
        headers = {'webhook-id': 'msg_p5jXN8AQM9LWM0D4loKWxJek', 'webhook-timestamp': '1614265330',
                   'webhook-signature': 'v1,bm9ldHU5eXRl v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE='}
        result = self.verify('standard', headers, '{"test": 2432232314}', 'whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw', verificationTime=1614265330)
        self.assertEqual((result['valid'], result['webhookId']), (True, headers['webhook-id']))

    def test_every_profile_verifies_what_it_signs(self):
        secret = 'whsec_' + base64.b64encode(b'k' * 32).decode()
        for profile in ('standard', 'github', 'stripe', 'slack', 'shopify', 'hmac'):
            with self.subTest(profile):
                signed = toolkit.webhook_sign({'webhookProfile': profile, 'signingSecret': secret, 'body': {'é': 1}, 'timestamp': 1000,
                                               'signatureHeader': 'X-Signature'}, None)
                config = {'verificationTime': 1010, 'signatureHeader': 'X-Signature'}
                self.assertTrue(self.verify(profile, signed['headers'], signed['body'], secret, **config)['valid'])
                self.assertFalse(self.verify(profile, signed['headers'], signed['body'] + ' ', secret, failOnInvalid=False, **config)['valid'])

    def test_replay_window(self):
        signed = toolkit.webhook_sign({'webhookProfile': 'stripe', 'signingSecret': self.SECRET, 'body': 'x', 'timestamp': 1000}, None)
        for now, code in ((1300, None), (1301, 'EXPIRED'), (700, None), (699, 'FUTURE')):
            with self.subTest(now=now):
                if code:
                    self.assertFault(code, self.verify, 'stripe', signed['headers'], 'x', verificationTime=now)
                else:
                    self.assertTrue(self.verify('stripe', signed['headers'], 'x', verificationTime=now)['valid'])

    def test_previous_secret_during_rotation(self):
        signed = toolkit.webhook_sign({'webhookProfile': 'github', 'signingSecret': self.SECRET, 'body': 'x'}, None)
        result = self.verify('github', signed['headers'], 'x', 'another long secret', previousSigningSecret=self.SECRET)
        self.assertEqual(result['matchedSecret'], 'previous')

    def test_a_parsed_body_cannot_be_verified(self):
        with self.assertRaises(MinaFault) as raised:
            self.verify('github', {'X-Hub-Signature-256': 'sha256=00'}, {'a': 1})
        self.assertEqual(raised.exception.fault_type, 'WEBHOOK_CONFIGURATION')


if __name__ == '__main__':
    unittest.main()
