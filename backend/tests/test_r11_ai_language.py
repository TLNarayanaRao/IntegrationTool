"""Round 11: plain-English gaps in AI Build's language layer, at the understanding and render level.

The end-to-end builds are covered by test_r11_ai_build_benchmark. Offline only.
"""
import unittest

from fastapi import HTTPException

from app import ai_autonomy
from app.ai_language import understand
from app.ai_understanding_api import _check
from app.ai_understanding_build import render


def systems(items):
    return [item['system'] for item in items]


class FileDestinationTests(unittest.TestCase):
    def test_a_bare_file_path_is_the_destination(self):
        u = understand('Every night read all rows from the Postgres table sales.orders and write them as a CSV file to /exports/sales.csv.')
        self.assertEqual(systems(u['sources']), ['jdbc'])
        self.assertEqual(systems(u['destinations']), ['file'])
        self.assertEqual(u['destinations'][0]['details']['path'], '/exports/sales.csv')
        self.assertFalse(u['openQuestions'])
        self.assertIn('Target path: "/exports/sales.csv".', render(u)['requirement'])

    def test_windows_paths_and_other_extensions(self):
        u = understand('Dump the Oracle table HR.EMPLOYEES into a CSV file at C:\\exports\\employees.csv every Sunday at 11pm.')
        self.assertEqual(u['destinations'][0]['details']['path'], 'C:\\exports\\employees.csv')
        self.assertEqual(u['trigger']['cron'], '0 23 * * 0')
        json_target = understand('Export all rows from the MySQL table shop.products to /data/out/products.json every day at 5am.')
        self.assertEqual(systems(json_target['destinations']), ['file'])

    def test_api_paths_are_not_files(self):
        u = understand('Listen on REST endpoint /customers/{id} for GET requests, look up the customer in the SQL Server table '
                       'dbo.Customers and return it as JSON.')
        self.assertNotIn('file', systems(u['sources']) + systems(u['destinations']))

    def test_sftp_folders_stay_sftp(self):
        u = understand('Every 10 minutes copy new files from the FTP folder /partner/out to the SFTP folder /archive/partner.')
        self.assertEqual(systems(u['sources']), ['ftp'])
        self.assertEqual(systems(u['destinations']), ['sftp'])


class ListingTests(unittest.TestCase):
    def test_s3_listing(self):
        u = understand('List the objects in the S3 bucket invoices-drop every hour and publish each key to the Kafka topic s3.keys.')
        self.assertEqual(u['sources'][0]['details'].get('action', '').lower(), 'list')
        text = render(u)['requirement']
        self.assertIn('Then use S3 List Objects.', text)
        self.assertIn('Source bucket: "invoices-drop".', text)

    def test_sftp_listing_and_synonyms(self):
        u = understand('At the top of every hour list the files in the SFTP folder /inbound and publish the names to Kafka topic sftp.listing.')
        self.assertIn('Then use SFTP Directory.', render(u)['requirement'])
        blobs = understand('Enumerate the blobs in the S3 bucket media-raw every 10 minutes and send each key to the SQS queue media-jobs.')
        self.assertEqual(blobs['sources'][0]['details'].get('action', '').lower(), 'list')

    def test_reading_one_object_is_not_a_listing(self):
        u = understand('Every hour read new JSON files from the S3 bucket partner-drop and load them into the BigQuery table analytics.events.')
        self.assertNotIn('action', u['sources'][0]['details'])

    def test_an_edited_understanding_keeps_the_listing(self):
        u = understand('List the objects in the S3 bucket invoices-drop every hour and publish each key to the Kafka topic s3.keys.')
        self.assertEqual(_check(u)['sources'][0]['details']['action'].lower(), 'list')
        u['sources'][0]['details']['action'] = 'delete'
        self.assertNotIn('action', _check(u)['sources'][0]['details'])


class EnrichmentCallTests(unittest.TestCase):
    def test_enrich_by_calling_a_url(self):
        u = understand('Take order events from Kafka topic orders, enrich them by calling https://pricing.example.com/api/price, '
                       'and publish the result to Kafka topic orders.priced.')
        self.assertEqual(systems(u['sources']), ['kafka'])
        self.assertEqual(systems(u['enrichment']), ['http'])
        self.assertEqual(u['enrichment'][0]['details']['url'], 'https://pricing.example.com/api/price')
        self.assertNotIn('url', u['sources'][0]['details'])  # the URL belongs to the call, not to Kafka
        self.assertIn('Enrichment URL: "https://pricing.example.com/api/price".', render(u)['requirement'])

    def test_call_to_get_a_value_and_lookups(self):
        u = understand('Receive orders from Kafka topic orders.new, call https://tax.example.com/v1/rate to get the tax rate for each '
                       'order and publish them to the Kafka topic orders.taxed.')
        self.assertEqual(systems(u['enrichment']), ['http'])
        self.assertEqual(systems(u['destinations']), ['kafka'])
        lookup = understand('Take shipments from the RabbitMQ queue shipments, look up the carrier by calling '
                            'https://carriers.example.com/api/lookup, then insert into the Postgres table shipments.')
        self.assertEqual(lookup['enrichment'][0]['details']['url'], 'https://carriers.example.com/api/lookup')

    def test_a_scheduled_call_is_still_the_source(self):
        u = understand('Every 5 minutes call the Stripe API to get new charges and publish them to Kafka topic stripe.charges.')
        self.assertEqual(systems(u['sources']), ['stripe'])
        self.assertFalse(u['enrichment'])
        rates = understand('Every 15 minutes call GET https://api.example.com/v2/rates and publish the response to the Kafka topic fx.rates.')
        self.assertEqual(systems(rates['sources']), ['http'])


class ScheduleTests(unittest.TestCase):
    def cron(self, text):
        return understand(text)['trigger'].get('cron')

    def test_new_schedule_phrases(self):
        self.assertEqual(self.cron('Pull all records from the Snowflake table SALES.ORDERS twice a day and push them to Kafka topic s.'), '0 0,12 * * *')
        self.assertEqual(self.cron('Twice a day at 6am and 6pm read the Postgres table a.b and send to Kafka topic t.'), '0 6,18 * * *')
        self.assertEqual(self.cron('Every Monday and Thursday at 9:30 read new leads from HubSpot and create them in Salesforce.'), '30 9 * * 1,4')
        self.assertEqual(self.cron('Every other day read the Oracle table X.Y and write them to /out/x.csv.'), '0 0 */2 * *')
        self.assertEqual(self.cron('Three times a day read the Postgres table a.b and send to Kafka topic t.'), '0 0,8,16 * * *')

    def test_schedule_words_inside_names_are_not_schedules(self):
        u = understand('Each weekday at 18:00 extract the orders from the Postgres table sales.orders and write them as a CSV '
                       'file to /exports/daily-orders.csv.')
        self.assertEqual(u['trigger']['cron'], '0 18 * * 1-5')
        self.assertFalse(u['openQuestions'])
        # A schedule word at the end of a sentence is still a schedule.
        self.assertEqual(self.cron('Sync the data daily.'), '0 0 * * *')
        self.assertEqual(self.cron('Read the Postgres table a.b and send to Kafka topic t daily.'), '0 0 * * *')


class SystemTests(unittest.TestCase):
    def test_more_databases_and_brokers(self):
        cases = {
            'Read messages from the NATS subject orders.created and store them in the Postgres table orders.': (['nats'], ['jdbc']),
            'Consume events from Azure Event Hubs hub telemetry and write them to the Cosmos DB container readings.': (['eventhubs'], ['cosmosdb']),
            'Read from the Redis stream orders and publish to Kafka topic orders.': (['redis'], ['kafka']),
            'Every 30 seconds query the Cassandra table metrics.events and post the rows to https://metrics.example.com/ingest.': (['cassandra'], ['http']),
            'Grab all rows from the SQLite table local_orders and write them to /tmp/orders.csv.': (['jdbc'], ['file']),
            'Every night copy the Redshift table finance.ledger into the Snowflake table FIN.LEDGER.': (['jdbc'], ['snowflake']),
            'Consume the Pulsar topic clicks and load them into the BigQuery table web.clicks.': (['pulsar'], ['bigquery']),
        }
        for text, (sources, destinations) in cases.items():
            with self.subTest(text=text):
                u = understand(text)
                self.assertEqual(systems(u['sources']), sources)
                self.assertEqual(systems(u['destinations']), destinations)

    def test_a_vendor_does_not_take_the_delivery_url(self):
        u = understand('Every 30 seconds query the Cassandra table metrics.events and post the rows to https://metrics.example.com/ingest.')
        self.assertNotIn('url', u['sources'][0]['details'])
        text = render(u)['requirement']
        self.assertIn('${properties.cassandraUrl}', text)
        self.assertIn('First run:', text)  # a 30-second repeat needs a first run time to be deployable

    def test_vendor_endpoint_named_next_to_it(self):
        u = understand('Every hour read accounts from the Salesforce API at https://acme.my.salesforce.com/services/data and publish them to Kafka topic crm.accounts.')
        self.assertEqual(u['sources'][0]['details'].get('url'), 'https://acme.my.salesforce.com/services/data')


class ErrorHandlingPhraseTests(unittest.TestCase):
    def test_phrases(self):
        cases = {
            'If anything goes wrong, send the message to the queue invoices.dlq.': 'dead_letter',
            'In case of errors park the message in the Kafka topic payments.errors.': 'dead_letter',
            'When something breaks, log the error.': 'log',
            'On failure email ops@example.com.': 'email',
        }
        for tail, action in cases.items():
            with self.subTest(tail=tail):
                u = understand('Listen to ActiveMQ queue invoices and forward each invoice to https://erp.example.com/api/invoices. ' + tail)
                self.assertIn(action, u['onError'])


class CoverageTests(unittest.TestCase):
    def test_a_literal_build_that_drops_a_named_destination_is_uncovered(self):
        requirement = ('Receive orders from Kafka topic orders.new, call https://tax.example.com/v1/rate to get the tax rate for '
                       'each order and publish them to the Kafka topic orders.taxed.')
        project = {'tasks': [{'activities': [
            {'id': 'a', 'type': 'kafka', 'config': {'operation': 'receive', 'topic': 'orders.new'}},
            {'id': 'b', 'type': 'http', 'config': {'operation': 'request', 'url': 'https://tax.example.com/v1/rate'}}],
            'transitions': [], 'input_schema': {}}]}
        rows = ai_autonomy.requirement_coverage(None, project, requirement)
        row = next(r for r in rows if r['clause'].startswith('Destination'))
        self.assertFalse(row['covered'], rows)
        project['tasks'][0]['activities'].append({'id': 'c', 'type': 'kafka', 'config': {'operation': 'publish', 'topic': 'orders.taxed'}})
        rows = ai_autonomy.requirement_coverage(None, project, requirement)
        self.assertTrue(all(r['covered'] for r in rows), rows)
        # An activity whose topic is still empty is left to the repair loop, not treated as a dropped endpoint.
        project['tasks'][0]['activities'][-1]['config'].pop('topic')
        row = next(r for r in ai_autonomy.requirement_coverage(None, project, requirement) if r['clause'].startswith('Destination'))
        self.assertTrue(row['covered'])
        self.assertEqual(row['evidence'], 'activity present, setting left for repair')

    def test_check_rejects_unknown_systems(self):
        with self.assertRaises(HTTPException):
            _check({'sources': [{'system': 'nope'}]})


if __name__ == '__main__':
    unittest.main()
