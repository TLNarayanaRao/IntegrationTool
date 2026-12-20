"""Round 11: AI Build project insights (explain, criteria, impact, estimate, fix suggestions, design document).

Everything is deterministic and offline; no test contacts a model provider or writes into backend/data.
"""
import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import ai_insights
from app.main import app

SECRET = 'hunter2-NOT-REAL'
TOKEN = 'tok-live-ABCDEFGHIJ'


def project():
    return {
        'id': 'r11-insights', 'name': 'Orders to ERP', 'description': 'Moves orders.',
        'resources': [{'id': 'kafka-1', 'type': 'kafka', 'name': 'Kafka Connection', 'config': {'password': SECRET}}],
        'properties': {'local': [{'key': 'erp.password', 'value': SECRET, 'data_type': 'password'},
                                 {'key': 'erp.url', 'value': 'https://erp.example.com'}]},
        'packaging': {'artifact_name': 'orders-erp', 'version': '1.2.0', 'format': 'mpkg', 'target': 'on-prem'},
        'tasks': [
            {'id': 'router', 'name': 'Router', 'kind': 'starter', 'activities': [
                {'id': 'recv', 'name': 'Receive', 'type': 'kafka', 'config': {'operation': 'receive', 'topic': 'orders.in'}},
                {'id': 'call', 'name': 'Call-Main', 'type': 'call_task', 'config': {'taskId': 'main'}},
                {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}},
                {'id': 'catch', 'name': 'Catch-All', 'type': 'catch', 'config': {}},
                {'id': 'mail', 'name': 'Email-Failure', 'type': 'basic', 'config': {'operation': 'email_send', 'to': 'ops@example.com'}},
                {'id': 'rethrow', 'name': 'Rethrow', 'type': 'rethrow', 'config': {}}],
             'transitions': [{'id': 't1', 'source': 'recv', 'target': 'call'}, {'id': 't2', 'source': 'call', 'target': 'end'},
                             {'id': 't3', 'source': 'catch', 'target': 'mail'}, {'id': 't4', 'source': 'mail', 'target': 'rethrow'}]},
            {'id': 'main', 'name': 'Main', 'kind': 'subtask', 'input_schema': {
                'type': 'object', 'properties': {'customer': {'type': 'object', 'properties': {'id': {'type': 'string'}}},
                                                 'amount': {'type': 'number'}}},
             'activities': [
                 {'id': 'start', 'name': 'Start', 'type': 'start', 'config': {}},
                 {'id': 'skip', 'name': 'Skip-Small', 'type': 'log', 'config': {'operation': 'write'}},
                 {'id': 'map', 'name': 'Map-Order', 'type': 'mapper', 'config': {'mappings': [
                     {'target': 'clientId', 'expression': '${input.customer.id}'}, {'target': 'total', 'expression': '${input.amount}'}]}},
                 {'id': 'post', 'name': 'Post-ERP', 'type': 'http', 'config': {
                     'operation': 'request', 'method': 'POST', 'url': 'https://user:' + SECRET + '@erp.example.com/orders?apikey=' + TOKEN,
                     'headers': [{'name': 'Authorization', 'value': 'Bearer ' + TOKEN}],
                     'advanced': {'retryEnabled': True, 'retryCount': 3, 'retryIntervalSeconds': 2, 'retryBackoff': 'exponential'}}},
                 {'id': 'done', 'name': 'Done', 'type': 'end', 'config': {}}],
             'transitions': [{'id': 'm1', 'source': 'start', 'target': 'skip', 'type': 'success_condition',
                              'condition': '${input.amount} < 10'},
                             {'id': 'm2', 'source': 'start', 'target': 'map', 'type': 'success_no_match'},
                             {'id': 'm3', 'source': 'map', 'target': 'post'}, {'id': 'm4', 'source': 'post', 'target': 'done'}]},
            {'id': 'nightly', 'name': 'Nightly', 'kind': 'starter', 'activities': [
                {'id': 'timer', 'name': 'Timer', 'type': 'timer', 'config': {'scheduleMode': 'cron', 'cronExpression': '0 2 * * *'}},
                {'id': 'q', 'name': 'Read-Orders', 'type': 'jdbc', 'config': {'operation': 'query', 'sql': 'SELECT * FROM sales.orders'}}],
             'transitions': [{'id': 'n1', 'source': 'timer', 'target': 'q'}]},
        ],
        'test_suites': {'Router checks': {'cases': [
            {'name': 'accepted', 'task': 'Router', 'input': {'customer': {'id': 'C1'}, 'amount': 42},
             'mocks': [{'task': 'Router', 'activity': 'recv'}, {'task': 'Main', 'activity': 'post'}],
             'verify': [{'task': 'Main', 'activity': 'post', 'times': 1}]}]}},
    }


def assert_no_secret(case, value):
    text = json.dumps(value)
    case.assertNotIn(SECRET, text)
    case.assertNotIn(TOKEN, text)


class ExplainTests(unittest.TestCase):
    def test_explains_tasks_triggers_branches_and_fault_paths(self):
        result = ai_insights.explain_project(project())
        tasks = {t['name']: t for t in result['tasks']}
        self.assertIn('Kafka', tasks['Router']['trigger'])
        self.assertIn('orders.in', tasks['Router']['trigger'])
        self.assertEqual(tasks['Main']['trigger'], 'Called by Router.')
        self.assertIn('runs task Main', ' '.join(tasks['Router']['steps']))
        # The Catch path is error handling, not a processing step.
        self.assertFalse([s for s in tasks['Router']['steps'] if 'Email' in s])
        self.assertTrue(any('Email-Failure' in line for line in tasks['Router']['errorHandling']))
        self.assertTrue(any('${input.amount} < 10' in line for line in tasks['Main']['branches']))
        self.assertTrue(any('retries up to 3 times' in s and 'exponential' in s for s in tasks['Main']['steps']))
        self.assertIn('02:00', tasks['Nightly']['trigger'])
        self.assertIn('table sales.orders', ' '.join(tasks['Nightly']['steps']))
        self.assertEqual(result['tests'], {'Router checks': 1})
        self.assertIn('### Main', result['markdown'])

    def test_never_shows_secrets_or_url_query_strings(self):
        result = ai_insights.explain_project(project())
        assert_no_secret(self, result)
        self.assertIn('https://[redacted]@erp.example.com/orders', json.dumps(result))
        self.assertNotIn('apikey', json.dumps(result))

    def test_rejects_non_projects(self):
        with self.assertRaises(ValueError):
            ai_insights.explain_project({'name': 'x'})

    def test_contract_bound_receivers_show_their_openapi_method_and_path(self):
        # Found live: every REST receiver bound to an OpenAPI operation was explained as "POST /".
        contract = {'openapi': '3.0.0', 'paths': {
            '/hello': {'get': {'operationId': 'hello'}},
            '/orders/{id}': {'get': {'operationId': 'getOrder'}, 'parameters': []}}}
        def task(name, operation_id):
            return {'id': name, 'name': name, 'activities': [
                {'id': 'r', 'name': 'Receive', 'type': 'rest',
                 'config': {'operation': 'receiver', 'resourceId': 'api', 'operationId': operation_id}}], 'transitions': []}
        project = {'name': 'Hosted API', 'resources': [{'id': 'api', 'type': 'http', 'config': {'openApiDocument': json.dumps(contract)}}],
                   'tasks': [task('Hello', 'hello'), task('Order', 'getOrder'), task('Unknown', 'missing')]}
        triggers = [t['trigger'] for t in ai_insights.explain_project(project)['tasks']]
        self.assertIn('(GET /hello)', triggers[0])
        self.assertIn('(GET /orders/{id})', triggers[1])
        self.assertIn('(operation missing)', triggers[2])
        self.assertNotIn('path', project['tasks'][0]['activities'][0]['config'])  # the caller's project is untouched


class CriteriaTests(unittest.TestCase):
    REQUIREMENT = ('Consume orders from the Kafka topic orders.in, skip orders where amount is less than 10, '
                   'map customer.id to clientId and post them to https://erp.example.com/orders. '
                   'Retry 3 times on timeouts. On failure email ops@example.com.')

    def test_each_criterion_is_traced_to_activities_and_tests(self):
        result = ai_insights.acceptance_criteria(self.REQUIREMENT, project())
        rows = {row['id']: row for row in result['criteria']}
        self.assertEqual(rows['AC-source-1']['status'], 'tested')
        self.assertIn('Router / Receive', rows['AC-source-1']['activities'])
        self.assertEqual(rows['AC-deliver-1']['status'], 'tested')
        self.assertIn('Main / Post-ERP', rows['AC-deliver-1']['activities'])
        self.assertIn('Router checks / accepted', rows['AC-deliver-1']['tests'])
        self.assertNotEqual(rows['AC-rule-1']['status'], 'missing')
        self.assertIn('Main / Map-Order', rows['AC-map-1']['activities'])
        self.assertIn('AC-retry', rows)
        self.assertIn('AC-error-email', rows)
        self.assertEqual(sum(result['totals'].values()), len(result['criteria']))

    def test_a_missing_destination_is_reported(self):
        result = ai_insights.acceptance_criteria('Read orders from Kafka topic orders.in and write them to the SFTP folder /out.',
                                                 project())
        rows = {row['id']: row for row in result['criteria']}
        self.assertEqual(rows['AC-deliver-1']['status'], 'missing')
        self.assertIn('1 missing', result['summary'])


class ImpactTests(unittest.TestCase):
    def test_finds_mappings_conditions_contracts_and_tests(self):
        result = ai_insights.impact_analysis(project(), 'amount')
        kinds = {row['kind'] for row in result['references']}
        self.assertTrue({'condition', 'contract', 'mapping'} <= kinds, result['references'])
        self.assertEqual(result['tests'], ['Router checks / accepted'])
        self.assertEqual(result['risk'], 'high')
        self.assertIn('Main', result['tasks'])

    def test_dotted_paths_and_unused_fields(self):
        dotted = ai_insights.impact_analysis(project(), 'customer.id')
        self.assertTrue(any(row['where'] == 'customer.id' for row in dotted['references']))
        unused = ai_insights.impact_analysis(project(), 'warehouseCode')
        self.assertEqual(unused['risk'], 'none')
        self.assertIn('should not break', ' '.join(unused['advice']))

    def test_rejects_expressions(self):
        with self.assertRaises(ValueError):
            ai_insights.impact_analysis(project(), '${input.x}; drop')


class EstimateTests(unittest.TestCase):
    def test_runs_calls_and_latency(self):
        flows = {f['task']: f for f in ai_insights.estimate(project(), 5000)['flows']}
        self.assertEqual(flows['Nightly']['runsPerDay'], 1)
        self.assertEqual(flows['Router']['runsPerDay'], 5000)
        self.assertEqual(flows['Router']['basis'], 'assumed message volume')
        # Router runs Main through Call Sub Task: the HTTP call and the failure email count.
        self.assertIn('HTTP Request', flows['Router']['connectors'])
        self.assertGreater(flows['Router']['worstCaseLatencyMs'], 4 * 30000)  # 1 + 3 retries, each may time out
        self.assertNotIn('Main', flows)

    def test_cron_runs_per_day(self):
        self.assertEqual(ai_insights.runs_per_day('*/15 * * * *'), 96)
        self.assertEqual(ai_insights.runs_per_day('0 0,12 * * *'), 2)
        self.assertEqual(ai_insights.runs_per_day('30 9 * * 1-5'), 1)
        self.assertEqual(ai_insights.runs_per_day('0 * * * *'), 24)
        self.assertIsNone(ai_insights.runs_per_day('bad'))


class FixSuggestionTests(unittest.TestCase):
    def test_transient_fault_on_an_activity_without_retry(self):
        logs = [{'level': 'ERROR', 'activity': 'Read-Orders', 'faultType': 'JDBC_ERROR',
                 'message': f'connection refused; password={SECRET}'}]
        result = ai_insights.fix_suggestions('', logs, project())
        self.assertEqual(result['suggestions'][0]['id'], 'connection')
        self.assertEqual(result['activity'], 'Nightly / Read-Orders')
        self.assertIn('no retry policy', result['suggestions'][0]['steps'][0])
        assert_no_secret(self, result)

    def test_classifies_common_faults(self):
        cases = {'HTTP 401 Unauthorized': 'auth', 'ORA-00942: table or view does not exist': 'not_found',
                 '429 Too Many Requests': 'rate_limit', 'Read timed out': 'timeout',
                 'Expecting value: line 1 column 1 (char 0)': 'parse', 'duplicate key value violates unique constraint': 'sql',
                 'Scheduler requires a date/time or local Run once option': 'scheduler',
                 'CERTIFICATE_VERIFY_FAILED': 'tls', 'something odd happened': 'unknown'}
        for fault, expected in cases.items():
            with self.subTest(fault=fault):
                self.assertEqual(ai_insights.fix_suggestions(fault)['suggestions'][0]['id'], expected)

    def test_empty_input_asks_for_a_fault(self):
        self.assertEqual(ai_insights.fix_suggestions('  ')['suggestions'], [])


class DesignDocumentTests(unittest.TestCase):
    def test_document_has_sections_and_no_secret(self):
        document = ai_insights.design_document(project(), CriteriaTests.REQUIREMENT + f' token: {TOKEN}')
        markdown = document['markdown']
        for heading in ('# Orders to ERP — design document', '## Requirement', '## Overview',
                        '## Acceptance criteria and traceability', '## Volume and latency estimate', '## Deployment'):
            self.assertIn(heading, markdown)
        self.assertEqual(document['filename'], 'Orders-to-ERP-design.md')
        assert_no_secret(self, document)


class InsightApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(os.environ, {'OPENAI_API_KEY': ''})
        cls.env.start()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()

    def test_routes(self):
        body = {'project': project()}
        explain = self.client.post('/api/ai/insights/explain', json=body)
        self.assertEqual(explain.status_code, 200, explain.text)
        self.assertEqual(len(explain.json()['tasks']), 3)
        criteria = self.client.post('/api/ai/insights/criteria', json={**body, 'requirement': CriteriaTests.REQUIREMENT})
        self.assertEqual(criteria.status_code, 200, criteria.text)
        impact = self.client.post('/api/ai/insights/impact', json={**body, 'field': 'amount'})
        self.assertEqual(impact.json()['risk'], 'high')
        estimate = self.client.post('/api/ai/insights/estimate', json={**body, 'messages_per_day': 10})
        self.assertEqual(estimate.json()['messagesPerDay'], 10)
        fix = self.client.post('/api/ai/insights/fix', json={**body, 'fault': '503 Service Unavailable'})
        self.assertEqual(fix.json()['suggestions'][0]['id'], 'connection')
        document = self.client.post('/api/ai/insights/document', json={**body, 'requirement': 'Kafka to ERP'})
        self.assertEqual(document.status_code, 200)
        for response in (explain, criteria, impact, estimate, fix, document):
            assert_no_secret(self, response.json())

    def test_errors(self):
        self.assertEqual(self.client.post('/api/ai/insights/explain', json={}).status_code, 422)
        self.assertEqual(self.client.post('/api/ai/insights/explain', json={'project': {'name': 'x'}}).status_code, 422)
        self.assertEqual(self.client.post('/api/ai/insights/impact', json={'project': project(), 'field': 'a;b'}).status_code, 422)
        self.assertEqual(self.client.post('/api/ai/insights/fix', json={'fault': 'x', 'use_recent_logs': True}).status_code, 422)
        missing = self.client.post('/api/ai/insights/explain', json={'project_id': 'r11-no-such-project-zz'})
        self.assertEqual(missing.status_code, 404)
        too_many = self.client.post('/api/ai/insights/estimate', json={'project': project(), 'messages_per_day': -1})
        self.assertEqual(too_many.status_code, 422)


if __name__ == '__main__':
    unittest.main()
