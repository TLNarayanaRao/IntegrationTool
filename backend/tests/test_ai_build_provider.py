"""AI Build model calls: retries, token usage and transports left out at install.

Offline: the provider call is replaced, so no model is ever contacted.
"""
import asyncio
import json
import os
import unittest
from unittest.mock import patch

from app import ai_builder

DESIGN = {'summary': 'Logs each order.', 'project': {
    'name': 'Orders', 'description': '', 'schemas': [], 'resources': [], 'packaging': {},
    'tasks': [{'id': 't', 'name': 'Orders', 'kind': 'starter', 'description': '', 'input_schema': {}, 'output_schema': {},
               'activities': [{'id': 's', 'type': 'start', 'name': 'Start', 'position': {'x': 0, 'y': 0}, 'config': {}},
                              {'id': 'l', 'type': 'log', 'name': 'Log', 'position': {'x': 200, 'y': 0}, 'config': {'message': 'order'}},
                              {'id': 'e', 'type': 'end', 'name': 'End', 'position': {'x': 400, 'y': 0}, 'config': {}}],
               'transitions': [{'id': 'a', 'source': 's', 'target': 'l', 'type': 'success', 'label': '', 'condition': ''},
                               {'id': 'b', 'source': 'l', 'target': 'e', 'type': 'success', 'label': '', 'condition': ''}]}]}}


def answer(design, status='completed', tokens=(100, 50)):
    text = design if isinstance(design, str) else json.dumps(design)
    return {'status': status, 'usage': {'input_tokens': tokens[0], 'output_tokens': tokens[1]},
            'output': [{'content': [{'type': 'output_text', 'text': text}]}]}


class ProviderTests(unittest.TestCase):
    def run_generate(self, answers, **options):
        sent = []

        async def fake(_client, _headers, payload):
            sent.append(payload)
            return answers.pop(0)
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-fixture-NOT-A-SECRET'}), \
                patch.object(ai_builder, '_provider_response', fake):
            result = asyncio.run(ai_builder.generate('Start, log each order and end.', 'project', **options))
        return result, sent

    def test_usage_is_reported_across_attempts(self):
        result, sent = self.run_generate([answer({'summary': 'x', 'project': None}), answer(DESIGN, tokens=(300, 120))])
        self.assertEqual(len(sent), 2, 'a design without a project is retried, not a crash')
        self.assertEqual(result['usage'], {'model': 'gpt-5', 'requests': 2, 'inputTokens': 400, 'outputTokens': 170})
        self.assertEqual(result['provider'], 'openai')

    def test_a_cut_off_answer_is_retried_shorter(self):
        result, sent = self.run_generate([answer('{"summary": "half', status='incomplete'), answer(DESIGN)])
        self.assertIn('was cut off', sent[1]['instructions'])
        self.assertEqual(result['project']['tasks'][0]['name'], 'Orders')

    def test_two_cut_off_answers_ask_to_narrow_the_requirement(self):
        with self.assertRaisesRegex(ValueError, 'Narrow the requirement'):
            self.run_generate([answer('', status='incomplete'), answer('', status='incomplete')])

    def test_transports_left_out_at_install_are_not_offered(self):
        _, sent = self.run_generate([answer(DESIGN)], excluded_groups=['Trading Partners', 'Kafka'])
        instructions = sent[0]['instructions']
        self.assertIn('not installed in this Studio, so never use them: Kafka, Trading Partners', instructions)
        catalog = json.loads(instructions.split('required editor fields]: ', 1)[1].split('. Use the exact type', 1)[0])
        offered = {row[0] for row in catalog}
        self.assertNotIn('kafka', offered)
        self.assertIn('log', offered)
        self.assertTrue(all(row[1] != 'edi_parse' for row in catalog))

    def test_request_accepts_excluded_groups(self):
        from app.models import AIBuildRequest
        request = AIBuildRequest(requirement='Start, log each order and end.', excluded_groups=['Kafka'])
        self.assertEqual(request.excluded_groups, ['Kafka'])
        self.assertEqual(AIBuildRequest(requirement='Start, log each order and end.').excluded_groups, [])


if __name__ == '__main__':
    unittest.main()
