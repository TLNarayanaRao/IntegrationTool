"""Plain-English requirements keep every instruction: built, configured, or listed as not built."""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.ai_language import understand
from app.ai_plain_english import clarify, reply_status
from app.ai_publication_route import extract_route
from app.main import app


class PlainEnglishGapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.environment = patch.dict(os.environ, {'OPENAI_API_KEY': ''})
        cls.environment.start()
        cls.context = TestClient(app)
        cls.client = cls.context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.context.__exit__(None, None, None)
        cls.environment.stop()

    def build(self, requirement):
        response = self.client.post('/api/ai/generate', json={'requirement': requirement, 'scope': 'project'})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    @staticmethod
    def steps(proposal, task=None):
        return [item for row in proposal['project']['tasks'] if task in (None, row['name']) for item in row['activities']]

    def step(self, proposal, operation, task=None):
        return next(item for item in self.steps(proposal, task) if item['config'].get('operation') == operation)

    def test_a_topic_without_its_broker_uses_the_broker_of_the_flow(self):
        text = 'Consume customers from Kafka topic customers.raw and publish them to customers.clean.'
        self.assertIn('to Kafka topic customers.clean', clarify(text))
        reading = understand(text)
        self.assertEqual(reading['destinations'][0]['details']['topic'], 'customers.clean')
        self.assertEqual(reading['openQuestions'], [])

    def test_names_that_are_not_topics_are_left_alone(self):
        for text in ('Consume orders from Kafka topic orders.in and send them to report.csv.',
                     'Consume orders from Kafka topic orders.in and send them to partner.example.com.',
                     'Consume orders from Kafka topic orders.in and send them to the queue orders.out.',
                     'Consume orders from Kafka topic a.b and publish them to RabbitMQ or to c.d.',
                     'Consume orders from Kafka topic orders.in and send an email to ops@example.org.'):
            self.assertEqual(clarify(text), text)

    def test_the_normal_reply_is_not_the_error_status(self):
        self.assertEqual(reply_status('Return 400 if orderId is missing, otherwise publish it and return 202.'), 202)
        self.assertIsNone(reply_status('Call the service and return 503 when it fails.'))
        self.assertIsNone(reply_status('Group 100 messages and 200 records.'))
        self.assertEqual(reply_status('Always respond with 410.'), 410)

    def test_required_fields_are_validated_with_the_requested_status(self):
        proposal = self.build('Expose a REST API POST /orders. Validate that orderId and amount are present, return 400 if they are missing, '
                              'otherwise publish the order to the RabbitMQ queue orders.new and return 202.')
        rules = {(rule['field'], rule['op']) for rule in proposal['understanding']['rules']}
        self.assertEqual(rules, {('orderId', 'exists'), ('amount', 'exists')})
        replies = {item['id']: item['config']['statusCode'] for item in self.steps(proposal, 'Router') if item['type'] == 'http_response'}
        self.assertEqual(replies, {'HTTP-Send-Response': 202, 'validation-failed': 400})

    def test_three_routes_keep_their_own_destination(self):
        proposal = self.build('Read orders from the Kafka topic orders.in. If country is US send to topic orders.us, '
                              'if country is DE send to topic orders.de, otherwise send to orders.other.')
        publication = next(task for task in proposal['project']['tasks'] if task['name'] == 'Publication')
        topics = {item['id']: item['config']['topic'] for item in publication['activities'] if item['type'] == 'kafka'}
        routes = {topics[edge['target']]: edge['condition'] for edge in publication['transitions'] if edge['target'] in topics}
        self.assertEqual(routes['orders.us'], '${input.request.country} = "US"')
        self.assertEqual(routes['orders.de'], 'not (${input.request.country} = "US") and (${input.request.country} = "DE")')
        self.assertEqual(routes['orders.other'], '')
        self.assertFalse([issue for issue in proposal['verification']['issues'] if 'MYPYUnit' in issue])

    def test_several_routes_need_an_otherwise(self):
        with self.assertRaisesRegex(ValueError, 'otherwise destination'):
            extract_route('If country is US send to Kafka topic a.us, if country is DE send to Kafka topic a.de.')

    def test_masking_is_configured_and_publishes_the_message_only(self):
        proposal = self.build('Consume customers from Kafka topic customers.raw, mask the ssn and email fields and publish them to customers.clean.')
        self.assertEqual(self.step(proposal, 'data_mask')['config']['maskPaths'], 'ssn\nemail')
        end = next(item for item in self.steps(proposal, 'Transformation') if item['type'] == 'end')
        self.assertEqual(end['config']['inputMappings']['value'], '${Mask-Sensitive-Data.payload}')

    def test_a_lookup_and_a_duplicate_check_are_not_dropped(self):
        proposal = self.build('When an order arrives on the JMS queue ORDERS.IN, look up the customer in the REST API '
                              'https://crm.example.org/customers/{customerId} and send the order to the JMS queue ORDERS.OUT.')
        self.assertEqual(self.step(proposal, 'request', 'Enrichment')['config']['method'], 'GET')
        proposal = self.build('Consume messages from the Kafka topic payments.in, ignore duplicate messages by paymentId, '
                              'and insert them into the Oracle table PAYMENTS.')
        self.assertEqual(self.step(proposal, 'deduplicate')['config']['messageKey'], '${input.request.paymentId}')
        self.assertTrue(any('already processed' in row['text'] for row in proposal['unbuilt']))

    def test_hosted_read_and_delete_requests(self):
        proposal = self.build('On GET /stock/{sku} call https://wms.example.org/stock/{sku} with a timeout of 5 seconds, retry twice, '
                              'and return 503 when it fails.')
        call = self.step(proposal, 'invoke')['config']
        self.assertEqual((call['method'], call['timeout'], call['url']), ('GET', 5, 'https://wms.example.org/stock/{sku}'))
        reply = next(item for item in self.steps(proposal, 'Router') if item['type'] == 'http_response')
        self.assertEqual((reply['config']['statusCode'], reply['config']['inputMappings']['body']), (200, '${activities.Call-Main.output.value}'))
        self.assertNotIn('json', [item['type'] for item in self.steps(proposal, 'Router')])

        proposal = self.build('On DELETE /customers/{id} delete the customer from the PostgreSQL table customers and return 204, '
                              'or 404 when the customer does not exist.')
        self.assertEqual(self.step(proposal, 'listen')['config']['method'], 'DELETE')
        self.assertEqual(self.step(proposal, 'delete')['type'], 'jdbc')
        self.assertIn('404', ' '.join(row['text'] for row in proposal['unbuilt']))

    def test_a_call_for_every_message_starts_from_the_queue(self):
        proposal = self.build('Call the SOAP service https://erp.example.org/ws/orders?wsdl operation CreateOrder for every message '
                              'on the RabbitMQ queue erp.orders.')
        self.assertEqual(self.steps(proposal, 'Router')[0]['type'], 'amqp')
        self.assertEqual(self.step(proposal, 'request_reply', 'Publication')['type'], 'soap')

    def test_what_is_not_built_is_listed(self):
        proposal = self.build('Every 5 minutes read CSV files from the SFTP folder /in/customers, insert each row into the PostgreSQL '
                              'table customers and move the file to /archive.')
        self.assertIn('move the file to /archive', proposal['unbuilt'][0]['text'])
        proposal = self.build('Receive XML invoices on POST /invoices, convert them to JSON and send them to the Kafka topic invoices.json.')
        self.assertNotIn('unbuilt', proposal)

    def test_understanding_first_build_reports_the_same_gaps(self):
        requirement = 'Consume products from Kafka topic products and insert or update them in the PostgreSQL table product by sku.'
        reading = self.client.post('/api/ai/understand', json={'requirement': requirement}).json()
        built = self.client.post('/api/ai/understand/build', json={'understanding': reading['understanding']}).json()
        self.assertIn('insert-or-update', built['unbuilt'][0]['action'])


if __name__ == '__main__':
    unittest.main()
