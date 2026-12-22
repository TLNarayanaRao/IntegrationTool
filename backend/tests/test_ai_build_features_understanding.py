"""Understanding-first AI Build: explain, answer, refine, templates, samples, model path.

Everything runs offline. The model path uses httpx.MockTransport; no request
leaves the process.
"""
import asyncio
import json
import os
import time
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import ai_understanding_features as features
from app.ai_language import understand
from app.main import app

OFFLINE = {'OPENAI_API_KEY': ''}


def activities(proposal):
    return {(task['name'], activity['id']): activity for task in proposal['project']['tasks'] for activity in task['activities']}


def find(proposal, kind, operation=None):
    return [a for a in activities(proposal).values() if a['type'] == kind and (operation is None or a['config'].get('operation') == operation)]


class UnderstandEndpointTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, OFFLINE)
        self.env.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.env.stop()

    def test_casual_typo_request_is_explained_and_redacted(self):
        text = ('grab orders from the kafak topic orders.v1 and shove them into postgress, skip orders where status is '
                'CANCELLED. password: hunter2')
        response = self.client.post('/api/ai/understand', json={'requirement': text})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        u = body['understanding']
        self.assertEqual([s['system'] for s in u['sources']], ['kafka'])
        self.assertEqual(u['sources'][0]['details']['topic'], 'orders.v1')
        self.assertEqual([d['system'] for d in u['destinations']], ['jdbc'])
        self.assertEqual(u['trigger']['type'], 'event')
        self.assertEqual(u['rules'], [{'kind': 'filter', 'field': 'status', 'op': '!=', 'value': 'CANCELLED'}])
        self.assertIn({'from': 'kafak', 'to': 'kafka'}, u['corrections'])
        self.assertTrue(body['ready'])
        dumped = json.dumps(body)
        self.assertNotIn('hunter2', dumped)
        self.assertIn('[redacted]', u['requirement'])
        self.assertIn('Filter when:', body['compiledRequirement'])
        # Samples exercise every rule.
        names = [case['expected'] for case in body['samples']['cases']]
        self.assertEqual(names, ['accepted', 'filtered'])

    def test_ambiguous_request_asks_with_suggestions_and_answer_resumes_build(self):
        body = self.client.post('/api/ai/understand', json={
            'requirement': 'Every 30 minutes pull from Oracle and maybe push to Snowflake or BigQuery.'}).json()
        questions = body['understanding']['openQuestions']
        self.assertFalse(body['ready'])
        question = next(q for q in questions if q['id'] == 'target')
        self.assertEqual(question['suggestions'], ['Snowflake', 'BigQuery'])
        blocked = self.client.post('/api/ai/understand/build', json={'understanding': body['understanding']})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        built = self.client.post('/api/ai/understand/build', json={'understanding': body['understanding'],
                                                                    'answers': {'target': 'Snowflake'}})
        self.assertEqual(built.status_code, 200, built.text)
        proposal = built.json()
        self.assertTrue(find(proposal, 'snowflake', 'insert'))
        timer = find(proposal, 'timer')[0]
        self.assertEqual(timer['config'].get('cronExpression'), '*/30 * * * *')
        self.assertEqual(proposal['verification']['passed'], proposal['verification']['total'])

    def test_answer_endpoint_resolves_questions(self):
        u = understand('Read the employees from somewhere and load them into Snowflake.')
        self.assertTrue(any(q['id'] == 'source' for q in u['openQuestions']), u['openQuestions'])
        body = self.client.post('/api/ai/understand/answer', json={'understanding': u, 'answers': {'source': 'Kafka topic hr.employees'}}).json()
        self.assertEqual([s['system'] for s in body['understanding']['sources']], ['kafka'])
        self.assertTrue(body['ready'])

    def test_edited_understanding_drives_the_build(self):
        u = self.client.post('/api/ai/understand', json={
            'requirement': 'Consume orders from the Kafka topic orders.in and publish them to the JMS queue ORDERS.OUT.'}).json()['understanding']
        u['rules'].append({'kind': 'validate', 'field': 'orderId', 'op': 'exists', 'value': None})
        u['retry'] = {'count': 4, 'intervalSeconds': 10, 'backoff': 'exponential', 'on': ['timeout'], 'notOn': []}
        u['onError'] = ['email']
        u['errorDetails'] = {'email': 'ops@example.com'}
        response = self.client.post('/api/ai/understand/build', json={'understanding': u})
        self.assertEqual(response.status_code, 200, response.text)
        proposal = response.json()
        compiled = proposal['understanding']['compiledRequirement']
        self.assertIn('Reject when:', compiled)
        self.assertIn('Retry publication 4 times every 10 seconds', compiled)
        email = find(proposal, 'basic', 'email_send')
        self.assertEqual(email[0]['config']['to'], 'ops@example.com')
        self.assertEqual(proposal['verification']['passed'], proposal['verification']['total'], proposal['verification'])
        jms = find(proposal, 'jms', 'send_message')[0]
        self.assertEqual(jms['config'].get('destination') or jms['config'].get('queue'), 'ORDERS.OUT')

    def test_invalid_edits_are_rejected(self):
        u = understand('Consume orders from Kafka and write them to S3.')
        u['sources'] = [{'system': 'mainframe-xyz'}]
        self.assertEqual(self.client.post('/api/ai/understand/build', json={'understanding': u}).status_code, 422)
        u = understand('Consume orders from Kafka and write them to S3.')
        u['trigger'] = {'type': 'schedule', 'cron': 'every day'}
        self.assertEqual(self.client.post('/api/ai/understand/build', json={'understanding': u}).status_code, 422)
        u = understand('Consume orders from Kafka and write them to S3.')
        u['rules'] = [{'field': 'x', 'op': 'drop table'}]
        self.assertEqual(self.client.post('/api/ai/understand/build', json={'understanding': u}).status_code, 422)


class RefineTests(unittest.TestCase):
    BASE = 'Every night at 2am read the invoices CSV from the SFTP server folder /out and load them into Snowflake.'

    def setUp(self):
        self.env = patch.dict(os.environ, OFFLINE)
        self.env.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.env.stop()

    def test_follow_up_instructions_edit_the_understanding(self):
        u = understand(self.BASE)
        u2, changes = features.refine(u, 'change the schedule to hourly')
        self.assertEqual(u2['trigger']['cron'], '0 * * * *')
        self.assertTrue(any(c.startswith('Schedule') for c in changes))
        u3, changes = features.refine(u2, 'also send failures to finance@example.com by email')
        self.assertIn('email', u3['onError'])
        self.assertEqual(u3['errorDetails'].get('email'), 'finance@example.com')
        u4, changes = features.refine(u3, 'add a filter for country = US')
        self.assertIn({'kind': 'filter', 'field': 'country', 'op': '=', 'value': 'US'}, u4['rules'])
        u5, changes = features.refine(u4, 'send to BigQuery instead of Snowflake')
        self.assertEqual([d['system'] for d in u5['destinations']], ['bigquery'])
        u6, changes = features.refine(u5, 'remove the filter on country')
        self.assertEqual(u6['rules'], [])
        u7, changes = features.refine(u6, 'retry 5 times every 30 seconds')
        self.assertEqual((u7['retry']['count'], u7['retry']['intervalSeconds']), (5, 30))
        u8, changes = features.refine(u7, 'stop sending failure emails')
        self.assertNotIn('email', u8['onError'])
        self.assertEqual(u8['refinements'][-1], 'stop sending failure emails')
        # The original understanding is never mutated.
        self.assertEqual(u['trigger']['cron'], '0 2 * * *')

    def test_unrecognized_instruction_reports_no_change(self):
        u = understand(self.BASE)
        same, changes = features.refine(u, 'make it nicer please')
        self.assertIn('No change was recognized', changes[0])
        self.assertEqual(same['destinations'], u['destinations'])

    def test_refine_endpoint_rebuilds_and_reports_impact(self):
        u = self.client.post('/api/ai/understand', json={
            'requirement': 'Consume orders from the Kafka topic orders.in and publish them to the JMS queue ORDERS.OUT.'}).json()['understanding']
        first = self.client.post('/api/ai/understand/build', json={'understanding': u}).json()
        response = self.client.post('/api/ai/understand/refine', json={
            'understanding': u, 'instruction': 'also email failures to ops@example.com', 'rebuild': True, 'proposal': first})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn('Added failure action: email', body['changes'])
        self.assertIn('Router / Email-Failure', body['impact']['added'])
        self.assertFalse(body['impact']['removed'])
        self.assertTrue(find(body['proposal'], 'basic', 'email_send'))


class TemplateAndSampleTests(unittest.TestCase):
    def test_every_template_is_understood_and_builds_green(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            gallery = client.get('/api/ai/templates').json()['templates']
            self.assertGreaterEqual(len(gallery), 45)
            self.assertEqual(len({t['id'] for t in gallery}), len(gallery))
            for template in gallery:
                body = client.post('/api/ai/understand', json={'requirement': template['requirement']}).json()
                questions = body['understanding']['openQuestions']
                if [q['id'] for q in questions] == ['mapping-files']:
                    # The example names a mapping sheet that is not attached here.
                    body = client.post('/api/ai/understand/answer', json={'understanding': body['understanding'],
                                       'answers': {'mapping-files': questions[0]['suggestions'][0]}}).json()
                self.assertTrue(body['ready'], (template['id'], body['understanding']['openQuestions']))
                self.assertTrue(body['understanding']['sources'] and body['understanding']['destinations'], template['id'])
                built = client.post('/api/ai/understand/build', json={'understanding': body['understanding']})
                self.assertEqual(built.status_code, 200, (template['id'], built.text))
                verification = built.json()['verification']
                self.assertEqual(verification['passed'], verification['total'], (template['id'], verification))

    def test_sample_documents_cover_each_rule_outcome(self):
        u = understand('Consume orders from Kafka topic orders. Only process orders where amount > 1000 and reject orders '
                       'without a customerId. Insert them into Postgres.')
        cases = features.sample_documents(u)['cases']
        by_outcome = {c['expected']: c['document'] for c in cases}
        self.assertEqual(set(by_outcome), {'accepted', 'filtered', 'validation-failed'})
        self.assertEqual(cases[0]['expected'], 'accepted')
        self.assertGreater(by_outcome['accepted']['amount'], 1000)
        self.assertIn('customerId', by_outcome['accepted'])
        self.assertLessEqual(by_outcome['filtered']['amount'], 1000)
        self.assertNotIn('customerId', by_outcome['validation-failed'])

    def test_generated_samples_are_verified_by_the_build(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            u = client.post('/api/ai/understand', json={'requirement': (
                'Consume orders from the Kafka topic orders.in. Skip orders where status is CANCELLED. '
                'Publish them to the JMS queue ORDERS.OUT.')}).json()['understanding']
            proposal = client.post('/api/ai/understand/build', json={'understanding': u}).json()
        results = proposal['sampleResults']
        self.assertEqual({r['expectedOutcome'] for r in results}, {'accepted', 'filtered'})
        self.assertTrue(all(r['status'] == 'passed' for r in results), results)


class GenerateAndDeveloperTests(unittest.TestCase):
    def test_generate_builds_free_form_english_from_its_understanding(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={
                'scope': 'project', 'router_framework': True,
                'requirement': 'grab orders from the kafak topic orders.v1 and shove them into postgress'})
        self.assertEqual(response.status_code, 200, response.text)
        proposal = response.json()
        self.assertIn('understanding', proposal)
        self.assertEqual(find(proposal, 'kafka', 'receive')[0]['config'].get('topic'), 'orders.v1')
        self.assertTrue(find(proposal, 'jdbc', 'insert'))

    def test_generate_keeps_the_literal_dialect(self):
        requirement = 'Source: Kafka Receive Message. Source topic: "a.b". Parse JSON. Target: Pub/Sub. Target topic: "c.d".'
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            proposal = client.post('/api/ai/generate', json={'scope': 'project', 'router_framework': True,
                                                             'requirement': requirement}).json()
        self.assertNotIn('understanding', proposal)

    def _develop(self, client, **body):
        job = client.post('/api/ai/develop', json=body)
        self.assertEqual(job.status_code, 202, job.text)
        job_id = job.json()['jobId']
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            view = client.get(f'/api/ai/develop/{job_id}').json()
            if view['status'] in ('completed', 'failed', 'cancelled'):
                return view
            time.sleep(0.05)
        self.fail('developer job did not finish')

    def test_autonomous_developer_follows_plain_english(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = self._develop(client, requirement=(
                'mapp the feilds: firstName -> FIRST_NM, lastName -> LAST_NM, uppercase both. '
                'Source is the workday API evry 6 hours, target is the oracle HR tabel.'))
        self.assertEqual(view['status'], 'completed', view)
        report = view['result']['report']
        self.assertIn('Workday', report['plan']['understanding']['summary'])
        self.assertFalse(report['questions']['blocking'])
        self.assertEqual(report['finalTests']['passed'], report['finalTests']['total'])
        timer = find(view['result']['proposal'], 'timer')[0]
        self.assertEqual(timer['config'].get('cronExpression'), '0 */6 * * *')

    def test_autonomous_developer_uses_a_reviewed_understanding(self):
        u = understand('Consume orders from the Kafka topic orders.in and publish them to the JMS queue ORDERS.OUT.')
        u['destinations'] = [{'system': 'pubsub', 'details': {'topic': 'orders.out'}}]
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = self._develop(client, requirement=u['requirement'], understanding=u)
        self.assertEqual(view['status'], 'completed', view)
        proposal = view['result']['proposal']
        self.assertTrue(find(proposal, 'pubsub', 'publish'))
        self.assertFalse(find(proposal, 'jms', 'send_message'))

    def test_autonomous_developer_asks_the_understanding_questions(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = self._develop(client, requirement='Sync the data from the old system somewhere every so often.')
        report = view['result']['report']
        self.assertTrue(report['questions']['blocking'], report['questions'])


class ModelPathTests(unittest.TestCase):
    """The model refines the deterministic understanding; every call is served by a MockTransport."""

    def _client(self, handler):
        return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5)

    def test_model_fills_gaps_and_never_overrides_local_facts(self):
        seen = []

        def handler(request):
            seen.append(request)
            payload = json.loads(request.content)
            self.assertEqual(payload['text']['format']['type'], 'json_schema')
            self.assertNotIn('hunter2', payload['input'])
            answer = {'sources': [{'system': 'sqs', 'topicOrQueue': 'ignored', 'path': ''}],
                      'destinations': [{'system': 'snowflake', 'topicOrQueue': '', 'path': ''}],
                      'trigger': 'event', 'cron': '', 'rules': [{'kind': 'filter', 'field': 'region', 'op': '=', 'value': 'EU'}],
                      'mappings': [], 'onError': ['log'], 'openQuestions': ['Which Snowflake table?']}
            return httpx.Response(200, json={'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(answer)}]}]})

        text = 'Take the leads from the marketing feed and land them in the warehouse. token: hunter2'
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-key'}), patch.object(features, '_client', self._client(handler)):
            result = asyncio.run(features.interpret(text))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].url.host, 'api.openai.com')
        self.assertEqual(result['provider'], 'openai')
        self.assertEqual([d['system'] for d in result['destinations']], ['snowflake'])
        self.assertEqual(result['rules'], [{'kind': 'filter', 'field': 'region', 'op': '=', 'value': 'EU'}])
        self.assertTrue(any(q['question'] == 'Which Snowflake table?' for q in result['openQuestions']))
        self.assertTrue(any('model filled in' in a for a in result['assumptions']))

        local = understand('Consume orders from the Kafka topic orders.in and publish them to the JMS queue ORDERS.OUT.')
        merged = features.merge_model(local, {'sources': [{'system': 'sqs', 'topicOrQueue': 'x', 'path': ''}],
                                              'destinations': [], 'trigger': 'schedule', 'cron': '0 0 * * *', 'rules': [],
                                              'mappings': [], 'onError': [], 'openQuestions': []})
        self.assertEqual([s['system'] for s in merged['sources']], ['kafka'])
        self.assertEqual(merged['trigger']['type'], 'event')

    def test_model_failure_falls_back_to_the_local_interpretation(self):
        def handler(request):
            return httpx.Response(500, json={'error': 'down'})
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-key'}), patch.object(features, '_client', self._client(handler)):
            result = asyncio.run(features.interpret('Consume orders from Kafka and write them to S3.'))
        self.assertEqual(result['provider'], 'local')
        self.assertEqual([d['system'] for d in result['destinations']], ['s3'])
        self.assertTrue(any('model was unavailable' in a for a in result['assumptions']))

    def test_model_output_is_validated(self):
        local = understand('Take the leads and land them somewhere.')
        merged = features.merge_model(local, {'sources': [{'system': 'not-a-system', 'topicOrQueue': '', 'path': ''}],
                                              'destinations': [], 'trigger': 'schedule', 'cron': 'rm -rf /',
                                              'rules': [{'kind': 'filter', 'field': 'a; drop', 'op': '=', 'value': 1}],
                                              'mappings': [{'source': '${x}', 'target': 'y', 'transform': None}],
                                              'onError': ['explode'], 'openQuestions': []})
        self.assertEqual(merged['sources'], [])
        self.assertNotIn('cron', merged['trigger'])
        self.assertEqual(merged['rules'], [])
        self.assertEqual(merged['mappings'], [])
        self.assertEqual(merged['onError'], [])


class CorpusBuildTests(unittest.TestCase):
    """A sample of the tuned corpus builds through the understanding with green generated suites."""

    def test_corpus_sample_builds_and_verifies(self):
        from app.ai_understanding_api import _build
        from backend.tests.test_ai_language_corpus import load
        entries = load('ai_language_corpus.json')
        built = 0
        with patch.dict(os.environ, OFFLINE):
            for entry in entries[::4]:
                u = understand(entry['text'])
                if u['openQuestions'] or not (u['sources'] or u['destinations']):
                    continue
                proposal = asyncio.run(_build(u, None, True))
                verification = proposal['verification']
                self.assertEqual(verification['passed'], verification['total'], (entry['id'], verification))
                built += 1
        self.assertGreaterEqual(built, 25)


if __name__ == '__main__':
    unittest.main()
