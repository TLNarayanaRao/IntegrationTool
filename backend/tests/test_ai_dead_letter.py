"""A requested dead letter keeps the original message and ends the job; both build modes generate it."""
import asyncio
import os
import time
import unittest
from collections import deque
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import ai_developer
from app.ai_activity_catalog import setup_gaps
from app.main import app
from app.models import Project
from app.runtime import WorkflowRuntime
from tests.test_ai_transformation_intent import FILES, REQUIREMENT

LITERAL = ('Consume JSON orders from the Kafka topic orders.created. Skip orders where status is CANCELLED. '
           'Send them to the GCP Pub/Sub topic orders.sales. Send failures to the dead letter topic orders.dlq.')
BROKERS = {
    'Kafka topic orders.out': ('kafka', 'message', 'topic'), 'GCP Pub/Sub topic orders.out': ('pubsub', 'data', 'topic'),
    'JMS queue orders.out': ('jms', 'message', 'destination'), 'AMQP queue orders.out': ('amqp', 'body', 'queueName'),
    'EMS queue orders.out': ('ems', 'message', 'queue')}


def router(project):
    return next(t for t in project['tasks'] if any(a['type'] == 'catch' for a in t['activities']))


def step(project, name):
    return next(a for a in router(project)['activities'] if a['id'] == name)


class DeadLetterTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'OPENAI_API_KEY': ''}))
        self.client = self.enterContext(TestClient(app))

    def generate(self, requirement, **files):
        response = self.client.post('/api/ai/generate', json={'requirement': requirement, 'scope': 'project', 'router_framework': True, **files})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        return body.get('project') or body['proposal']['project']

    def develop(self, requirement, **files):
        job = self.client.post('/api/ai/develop', json={'requirement': requirement, **files}).json()['jobId']
        for _ in range(600):
            view = self.client.get(f'/api/ai/develop/{job}').json()
            if view['status'] in ('completed', 'failed', 'cancelled'):
                return view['result']
            time.sleep(.05)
        self.fail('The run did not finish')

    def test_autonomous_run_verifies_free_wording_with_a_dead_letter_first_time(self):
        for files in (FILES, {}):
            with self.subTest(files=bool(files)):
                result = self.develop(REQUIREMENT, **files)
                report = result['report']
                self.assertEqual(result['status'], 'verified', report['remainingIssues'])
                self.assertEqual([it['failures'] for it in report['iterations']], [[]])
                self.assertEqual(report['buildRecovery'], [])
                self.assertEqual([row for row in report['quality'].get('coverage') or [] if isinstance(row, dict) and not row['covered']], [])

    def test_a_rule_missing_from_the_design_is_never_reported_as_verified(self):
        result = self.develop(REQUIREMENT.replace('Kafka topic orders.created', 'REST API'), **FILES)
        issues = ' '.join(result['report']['remainingIssues'])
        self.assertEqual(result['status'], 'partially verified')
        self.assertIn('Rule on orderId', issues)
        self.assertIn('Rule on status', issues)

    def test_every_broker_gets_its_payload_field_connection_and_the_original_message(self):
        for target, (kind, field, name) in BROKERS.items():
            with self.subTest(target=target):
                project = self.generate(REQUIREMENT.replace('Gcp Pubsub topic orders.pubsub.mao.topic', target))
                dead = step(project, 'Dead-Letter')
                self.assertEqual(dead['type'], kind)
                self.assertEqual(dead['config'][name], 'orders.dlq')
                self.assertIn('Kafka-Receive-Message', dead['config']['inputMappings'][field])
                resources = {r['id']: r['type'] for r in project['resources']}
                self.assertEqual(resources[dead['config']['resourceId']], kind)
                self.assertEqual([g for g in setup_gaps(router(project), dead, {}) if not g[0].startswith('@')], [])

    def test_literal_wording_does_not_drop_the_dead_letter(self):
        for project in (self.generate(LITERAL), self.develop(LITERAL)['proposal']['project']):
            self.assertEqual(step(project, 'Dead-Letter')['config']['topic'], 'orders.dlq')

    def run_router(self, unavailable=False):
        """Run the generated Router on in-memory brokers with a message that is not JSON."""
        project = self.generate(LITERAL)
        for resource in project['resources']:
            resource['config'] = {'mode': 'memory'}
        model = Project.model_validate({'id': 'dead-letter-test', **project})
        task = next(t for t in model.tasks if t.id == router(project)['id'])
        resources = {r.id: r for r in model.resources}
        runtime = WorkflowRuntime()
        kafka = next(r for r in model.resources if r.type == 'kafka')
        original, sent = runtime.execute, []

        async def execute(activity, ctx):
            if activity.id == 'Dead-Letter' and unavailable:
                raise PermissionError('dead letter denied')
            return await original(activity, ctx)

        async def scenario():
            key = f'kafka:{runtime._memory_connection(runtime._memory_owner({"project": model}, kafka), kafka.id)}:orders.created'
            runtime.messages.setdefault(key, deque()).append({'id': '1', 'data': 'not json', 'attributes': {}})
            with patch.object(runtime, 'execute', execute):
                result = await runtime.run(task, {}, resources, {}, project=model)
            for name, queue in runtime.messages.items():
                if name.startswith('pubsub:') and name.endswith(':orders.dlq'):
                    sent.extend(queue)
            return result, sent, len(runtime.messages.get(key) or ())
        return asyncio.run(scenario())

    def test_failed_message_is_parked_once_and_confirmed(self):
        result, sent, waiting = self.run_router()
        self.assertEqual(result.status, 'completed')
        self.assertEqual([m['data'] for m in sent], ['not json'])
        self.assertEqual(sent[0]['attributes']['errorActivity'], 'Parse-JSON')
        self.assertTrue(sent[0]['attributes']['errorType'])
        self.assertEqual(waiting, 0)

    def test_source_keeps_the_message_when_it_cannot_be_parked(self):
        result, sent, waiting = self.run_router(unavailable=True)
        self.assertEqual(result.status, 'failed')
        self.assertEqual((sent, waiting), ([], 1))

    def test_content_in_another_brokers_field_is_moved(self):
        item = {'id': 'Send', 'type': 'pubsub', 'config': {'operation': 'publish', 'inputMappings': {'message': '${A}'}}}
        self.assertEqual(ai_developer._field_strategies(item, 'data')[0], ('rename-payload', 'data'))


if __name__ == '__main__':
    unittest.main()
