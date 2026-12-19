"""Unit tests for the deterministic language techniques behind AI Build's understanding."""
import unittest

from app.ai_language import correct_word, describe_cron, normalize, parse_schedule, understand
from app.ai_redaction import redact


class TypoTests(unittest.TestCase):
    def test_misspellings_are_corrected_against_the_vocabulary(self):
        for wrong, right in (('kafak', 'kafka'), ('postgress', 'postgres'), ('recieve', 'receive'), ('snowflak', 'snowflake'),
                             ('salesfroce', 'salesforce')):
            self.assertEqual(correct_word(wrong), right, wrong)

    def test_real_words_and_identifiers_are_kept(self):
        for word in ('delivery', 'deliveries', 'transport', 'encrypted', 'uploads', 'orders'):
            self.assertEqual(correct_word(word), word)
        text, corrections = normalize('Publish to the queue DELIVERY.OUT and the topic orders.v1 for customerId')
        self.assertIn('delivery.out', text)
        self.assertIn('customerid', text)
        self.assertFalse(corrections)

    def test_upper_case_names_keep_their_spelling_in_details(self):
        u = understand('Publish each delivery to the IBM MQ queue DELIVERY.OUT.')
        self.assertEqual(u['destinations'][0]['details']['queue'], 'DELIVERY.OUT')


class ScheduleTests(unittest.TestCase):
    CASES = {
        'every 15 minutes': '*/15 * * * *',
        'nightly at 2am': '0 2 * * *',
        'weekdays at 9': '0 9 * * 1-5',
        'every hour': '0 * * * *',
        'every monday at 6:30 pm': '30 18 * * 1',
        'on the 1st of every month at midnight': '0 0 1 * *',
    }

    def test_schedules_in_words_become_cron(self):
        for phrase, cron in self.CASES.items():
            self.assertEqual(parse_schedule(phrase).get('cron'), cron, phrase)

    def test_cron_descriptions_are_readable(self):
        self.assertEqual(describe_cron('*/15 * * * *'), 'Every 15 minutes')
        self.assertEqual(describe_cron('0 9 * * 1-5'), 'At 09:00 on weekdays')
        self.assertEqual(describe_cron('0 */6 * * *'), 'Every 6 hours')
        self.assertEqual(describe_cron('0 9 1-7 * 1'), 'At 09:00 on the first Monday of the month')

    def test_conflicting_schedules_are_questions(self):
        u = understand('Pull invoices from the billing API every hour and also nightly at 3am, load them into Snowflake.')
        self.assertTrue(any(q['id'] == 'schedule' for q in u['openQuestions']), u['openQuestions'])


class ConditionTests(unittest.TestCase):
    def test_filters_validations_and_negations(self):
        u = understand('Consume payments from Kafka. Only if amount > 1000. Skip payments whose status is VOID or DRAFT. '
                       'Reject payments without a currency. Insert them into Postgres.')
        rules = {(r['kind'], r['field'], r['op'], str(r['value'])) for r in u['rules']}
        self.assertIn(('filter', 'amount', '>', '1000'), rules)
        self.assertIn(('filter', 'status', 'not in', "['VOID', 'DRAFT']"), rules)
        self.assertIn(('validate', 'currency', 'exists', 'None'), rules)

    def test_filters_and_validations_in_one_sentence(self):
        u = understand('Only process orders where amount > 1000 and status is NEW and reject orders without a customerId.')
        rules = {(r['kind'], r['field'], r['op']) for r in u['rules']}
        self.assertEqual(rules, {('filter', 'amount', '>'), ('filter', 'status', '='), ('validate', 'customerId', 'exists')})

    def test_retry_negation(self):
        u = understand("Post orders to the REST API. Retry 3 times on 503 but don't retry on 400.")
        self.assertEqual(u['retry']['count'], 3)
        self.assertIn('400', u['retry']['notOn'])


class ClauseTests(unittest.TestCase):
    def test_details_stay_in_their_clause(self):
        u = understand('When a JSON file lands in the folder /data/inbound, publish each record to the RabbitMQ queue '
                       'shipments.in and move failures to the folder /data/failed.')
        self.assertEqual(u['sources'][0]['details'], {'path': '/data/inbound'})
        self.assertEqual(u['destinations'][0]['details'], {'queue': 'shipments.in'})
        self.assertEqual(u['errorDetails'].get('path'), '/data/failed')

    def test_hosting_cues_do_not_leak_across_clauses(self):
        u = understand('Receive orders over AS2 from our trading partner, verify the signature and post the orders to the ERP API.')
        self.assertEqual([d['system'] for d in u['destinations']], ['http'])

    def test_mappings_keep_the_written_case(self):
        u = understand('Read rows and map Cost Center to costCenter and Amount to amount.')
        pairs = {(m['source'], m['target']) for m in u['mappings']}
        self.assertIn(('Amount', 'amount'), pairs)


class RedactionTests(unittest.TestCase):
    def test_secrets_are_masked(self):
        text = ('password: hunter2, api key = sk_live_abcdefghijklmnop, url https://bob:pw@example.com/x '
                'Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghijk')
        masked = redact(text)
        for secret in ('hunter2', 'sk_live_abcdefghijklmnop', 'bob:pw', 'eyJhbGciOiJIUzI1NiJ9'):
            self.assertNotIn(secret, masked)
        self.assertNotIn('hunter2', understand('Sync Kafka to S3. password: hunter2')['normalizedText'])


class CasualPhrasingTests(unittest.TestCase):
    """Phrasings found in a live check of a casual chat-style requirement."""
    REQUIREMENT = ('hey, every weekday at 7am grab new orders from postgress and push them to salesforce. '
                   'skip anything where status is CANCELLED. map order.id to OrderNumber__c and uppercase the customer name. '
                   'if it fails retry 3 times then email ops@example.com')

    def test_skip_anything_where_is_a_filter(self):
        rules = understand(self.REQUIREMENT)['rules']
        self.assertIn({'kind': 'filter', 'field': 'status', 'op': '!=', 'value': 'CANCELLED'},
                      [{k: r[k] for k in ('kind', 'field', 'op', 'value')} for r in rules])

    def test_two_word_field_after_uppercase_keeps_both_words(self):
        mappings = understand(self.REQUIREMENT)['mappings']
        upper = [m for m in mappings if m.get('transform') == 'uppercase']
        self.assertEqual([m['source'] for m in upper], ['customerName'])
        self.assertIn({'source': 'order.id', 'target': 'OrderNumber__c', 'transform': None}, mappings)

    def test_uppercase_before_a_joining_word_keeps_one_word(self):
        mappings = understand('Read orders from Kafka topic orders, uppercase the status and send them to Postgres.')['mappings']
        self.assertEqual([m['source'] for m in mappings if m.get('transform') == 'uppercase'], ['status'])

if __name__ == '__main__':
    unittest.main()
