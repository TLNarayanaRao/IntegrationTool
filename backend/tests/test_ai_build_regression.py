"""Regression tests for AI Build fixes found in the end-to-end pipeline review."""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import ai_builder
from app.ai_build_service import build_design
from app.ai_builder import local_proposal
from app.main import app
from app.models import AIBuildRequest, Project
from app.runtime import WorkflowRuntime

LISTENER = 'Host POST /orders using an HTTP Listener. Parse JSON. Send response.'
REAL_CLIENT = httpx.AsyncClient


def activities(proposal):
    return {item['type'] + '/' + item['config']['operation']: item['config']
            for task in proposal['project']['tasks'] for item in task['activities']}


class ProviderFixture:
    """Route the model provider to an in-process handler. Never reaches the network."""

    def __init__(self, handler):
        self.handler, self.calls = handler, 0

    def __call__(self, request):
        self.calls += 1
        return self.handler(request)

    def post(self, **request):
        factory = lambda **options: REAL_CLIENT(transport=httpx.MockTransport(self), **options)
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-fixture-NOT-A-SECRET'}), \
                patch('app.ai_builder.httpx.AsyncClient', side_effect=factory), TestClient(app) as client:
            return client.post('/api/ai/generate', json={'scope': 'task', 'requirement': LISTENER, **request})


def model_reply(text, status='completed'):
    return httpx.Response(200, json={'status': status, 'output': [{'content': [{'type': 'output_text', 'text': text}]}]})


def valid_design():
    return {'summary': 'Listener flow', 'project': local_proposal(LISTENER, 'task')['project']}


class DeclaredSettingTests(unittest.TestCase):
    def test_sentence_full_stop_is_not_part_of_a_declared_value(self):
        proposal = local_proposal('Scheduler first run: 2030-01-01T00:00:00. Log.', 'task')
        self.assertEqual(activities(proposal)['timer/schedule']['scheduledDateTime'], '2030-01-01T00:00:00')
        proposal = local_proposal('Start. HTTP Request target url: https://example.test/orders.', 'task')
        self.assertEqual(activities(proposal)['http/request']['url'], 'https://example.test/orders')
        # Quoted values and relative parent paths stay exactly as written.
        proposal = local_proposal('Start. HTTP Request target url: "https://example.test/a." Log.', 'task')
        self.assertEqual(activities(proposal)['http/request']['url'], 'https://example.test/a.')
        proposal = local_proposal('Read a file with path: .. then log.', 'task')
        self.assertEqual(activities(proposal)['file/read']['path'], '..')


class FileTargetTests(unittest.TestCase):
    def test_file_writer_never_inherits_the_source_file_path(self):
        proposal = local_proposal('Read a file path: /data/in.json. Write the result to a file.', 'task')
        configs = activities(proposal)
        self.assertEqual(configs['file/read']['path'], '/data/in.json')
        self.assertNotIn('path', configs['file/write'])
        self.assertNotIn('destination', configs['file/read'])
        self.assertNotIn('destination', configs['file/write'])
        # A lone writer still reads a generic path.
        proposal = local_proposal('Start. Write to a file with path: /data/out.json.', 'task')
        self.assertEqual(activities(proposal)['file/write']['path'], '/data/out.json')

    def test_generated_read_parse_write_flow_runs_and_leaves_the_source_intact(self):
        with TemporaryDirectory() as folder:
            source, target = Path(folder, 'in.json'), Path(folder, 'out.json')
            source.write_text('{"orderId": "A1"}', encoding='utf-8')
            requirement = (f'Start. Read a file with path: {source}. Parse JSON. Render JSON. '
                           f'Write to a file with destination: {target}.')
            proposal = asyncio.run(build_design(AIBuildRequest(scope='task', requirement=requirement)))
            project = Project.model_validate({**proposal['project'], 'id': 'ai-file-flow'})
            task = project.tasks[0]
            result = asyncio.run(WorkflowRuntime().run(task, {}, {item.id: item for item in project.resources},
                                                       project=project))
            self.assertEqual(result.status, 'completed', result.logs)
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'orderId': 'A1'})
            self.assertEqual(source.read_text(encoding='utf-8'), '{"orderId": "A1"}')


class CredentialTests(unittest.TestCase):
    def test_inline_credentials_are_rejected_in_every_scope_before_any_model_call(self):
        requirements = [
            'Start. HTTP Request target url: https://user:hunter2@example.test/orders',
            'Start. HTTP Request. api key: abc123',
            'Receive from Kafka topic a.in. Publish to Kafka topic a.out. password=hunter2',
        ]
        provider = ProviderFixture(lambda request: model_reply(json.dumps(valid_design())))
        for scope in ('task', 'project'):
            for requirement in requirements:
                with self.subTest(scope=scope, requirement=requirement):
                    response = provider.post(scope=scope, requirement=requirement)
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertIn('Leave credentials out of the prompt', response.json()['detail'])
                    self.assertNotIn('hunter2', response.text)
        self.assertEqual(provider.calls, 0)

    def test_fenced_sql_and_credential_free_urls_are_design_data(self):
        requirement = ('Receive from Kafka topic orders.in. Parse JSON. Use JDBC Update.\n'
                       '```sql\nUPDATE users SET password = ? WHERE id = ?\n```\n'
                       'Notify https://user@example.test/hooks as documentation.')
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            proposal = asyncio.run(build_design(AIBuildRequest(scope='task', requirement=requirement)))
        self.assertIn('password = ?', activities(proposal)['jdbc/update']['sql'])


class ProviderResponseTests(unittest.TestCase):
    def test_provider_envelope_faults_are_bad_gateway(self):
        cases = {
            'html body': lambda request: httpx.Response(200, text='<html>gateway</html>'),
            'array body': lambda request: httpx.Response(200, json=[1, 2]),
            'output object': lambda request: httpx.Response(200, json={'output': 'text'}),
            'nested body': lambda request: httpx.Response(200, content=b'[' * 200000),
            'timeout': lambda request: (_ for _ in ()).throw(httpx.ReadTimeout('slow', request=request)),
            'rate limit': lambda request: httpx.Response(429, json={'error': 'rate limited'}),
            'server error': lambda request: httpx.Response(503, text='busy'),
        }
        for name, handler in cases.items():
            with self.subTest(name):
                response = ProviderFixture(handler).post()
                self.assertEqual(response.status_code, 502, response.text)
                self.assertNotIn('sk-fixture', response.text)

    def test_oversized_provider_response_is_rejected_while_streaming(self):
        design = json.dumps({**valid_design(), 'padding': 'x' * 4096})
        with patch.object(ai_builder, 'MAX_PROVIDER_RESPONSE_BYTES', 2048):
            response = ProviderFixture(lambda request: model_reply(design)).post()
        self.assertEqual(response.status_code, 502, response.text)
        self.assertIn('size limit', response.json()['detail'])

    def test_deeply_nested_model_output_is_a_rejected_design_not_a_server_error(self):
        provider = ProviderFixture(lambda request: model_reply('[' * 200000))
        response = provider.post()
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(provider.calls, 2)

    def test_model_cannot_supply_review_or_verification_results(self):
        spoofed = {**valid_design(), 'verification': {'status': 'isolated checks passed', 'total': 99, 'passed': 99},
                   'planningDecisions': ['Approved by security.'], 'deliveryChecks': ['Exactly once.'],
                   'provider': 'local-blueprint', 'padding': 'x' * 1000}
        response = ProviderFixture(lambda request: model_reply(json.dumps(spoofed))).post()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['provider'], 'openai')
        self.assertEqual(body['summary'], 'Listener flow')
        for key in ('verification', 'deliveryChecks', 'padding'):
            self.assertNotIn(key, body)
        self.assertNotIn('Approved by security.', body.get('planningDecisions', []))
        Project.model_validate({**body['project'], 'id': 'ai-model-design'})


class RequestTests(unittest.TestCase):
    def test_invalid_current_task_is_reported_as_request_data(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={
                'scope': 'task', 'requirement': 'Parse JSON and log it.',
                'current_task': {'id': 'orders', 'activities': 'not-a-list'}})
        self.assertEqual(response.status_code, 422)
        self.assertIn('current task is not a valid MINA task', response.json()['detail'])

    def test_concurrent_builds_do_not_share_mutable_state(self):
        requests = [
            AIBuildRequest(scope='project', requirement='Consume orders from Kafka topic orders.in. Parse JSON. '
                                                        'Publish to Kafka topic orders.out.'),
            AIBuildRequest(scope='project', requirement='Expose REST API POST /orders with a REST receiver. '
                                                        'Parse XML. Send SAP IDoc ORDERS05.'),
            AIBuildRequest(scope='task', requirement=LISTENER),
        ]

        async def compare():
            serial = [json.dumps(await build_design(item), sort_keys=True) for item in requests]
            together = await asyncio.gather(*(build_design(item) for item in requests * 2))
            return serial * 2, [json.dumps(item, sort_keys=True) for item in together]

        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            expected, actual = asyncio.run(compare())
        self.assertEqual(actual, expected)


if __name__ == '__main__':
    unittest.main()
