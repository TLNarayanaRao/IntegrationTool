"""Final review: everything AI Build sends to a model provider is redacted.

The provider is an httpx.MockTransport; nothing leaves the process.
"""
import asyncio
import json
import os
import unittest
from unittest.mock import patch

import httpx

from app import ai_builder

REAL_CLIENT = httpx.AsyncClient
SECRETS = ('hunter2-fenced', 'tok-abc123-inline', 'AKIAABCDEFGHIJKLMNOP', 'pw-in-context', 'story-secret-xyz')


class Capture:
    def __init__(self):
        self.bodies = []

    def __call__(self, request):
        self.bodies.append(request.content.decode())
        return httpx.Response(200, json={'status': 'completed', 'output': [
            {'content': [{'type': 'output_text', 'text': json.dumps({'summary': '', 'project': {'tasks': [], 'resources': []}})}]}]})

    def run(self, coroutine_factory):
        factory = lambda **options: REAL_CLIENT(transport=httpx.MockTransport(self), **options)
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-fixture-NOT-A-SECRET'}), \
                patch('app.ai_builder.httpx.AsyncClient', side_effect=factory):
            try:
                asyncio.run(coroutine_factory())
            except Exception:  # the empty design is rejected after the request was captured
                pass
        return self.bodies


REQUIREMENT = ('Receive orders from Kafka topic orders.in and send them to GCP Pub/Sub topic orders.out. '
               'The token: tok-abc123-inline is for testing, access key AKIAABCDEFGHIJKLMNOP.\n'
               '```json\n{"orderId": "A1", "password": "hunter2-fenced"}\n```')


class ModelRequestRedactionTests(unittest.TestCase):
    def assert_clean(self, bodies):
        self.assertTrue(bodies, 'the provider was not called')
        for body in bodies:
            for secret in SECRETS:
                self.assertNotIn(secret, body)

    def test_build_request_redacts_requirement_and_design_context(self):
        capture = Capture()
        bodies = capture.run(lambda: ai_builder.generate(REQUIREMENT, 'task',
                                                         design_context='Connection notes: password=pw-in-context'))
        self.assert_clean(bodies)
        # Design data that is not a credential still reaches the model.
        self.assertIn('orders.in', bodies[0])
        self.assertIn('A1', bodies[0])

    def test_story_request_redacts_the_story(self):
        capture = Capture()
        story = REQUIREMENT + '\nsecret = story-secret-xyz'
        bodies = capture.run(lambda: ai_builder.generate(story, 'task', source_is_story=True,
                                                         flow_metadata={'summary': 'Orders'}))
        self.assert_clean(bodies)


if __name__ == '__main__':
    unittest.main()
