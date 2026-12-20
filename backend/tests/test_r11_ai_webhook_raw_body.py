"""AI Build turns on Keep raw request text when a webhook signature is verified behind a listener."""
import unittest

from app.ai_autonomy import keep_webhook_raw_body


def task(*activities):
    return {'id': 't', 'name': 'Receive', 'activities': list(activities)}


LISTENER = {'id': 'in', 'name': 'HTTP Listener', 'type': 'http_listener', 'config': {'operation': 'listen', 'path': '/hooks'}}
VERIFY = {'id': 'v', 'name': 'Verify Webhook Signature', 'type': 'basic', 'config': {'operation': 'webhook_verify'}}
HASH = {'id': 'h', 'name': 'Hash Payload', 'type': 'basic', 'config': {'operation': 'hash_payload'}}


class WebhookRawBodyTests(unittest.TestCase):
    def test_listener_keeps_raw_body_when_the_task_verifies_a_webhook(self):
        tasks = [task({**LISTENER, 'config': dict(LISTENER['config'])}, VERIFY)]
        applied = []
        keep_webhook_raw_body(tasks, applied)
        self.assertIs(tasks[0]['activities'][0]['config']['keepRawBody'], True)
        self.assertEqual([step['step'] for step in applied], ['webhook-raw-body'])

    def test_other_tasks_are_left_alone(self):
        tasks = [task({**LISTENER, 'config': dict(LISTENER['config'])}, HASH)]
        applied = []
        keep_webhook_raw_body(tasks, applied)
        self.assertNotIn('keepRawBody', tasks[0]['activities'][0]['config'])
        self.assertEqual(applied, [])

    def test_already_enabled_is_not_reported_again(self):
        tasks = [task({**LISTENER, 'config': {**LISTENER['config'], 'keepRawBody': True}}, VERIFY)]
        applied = []
        keep_webhook_raw_body(tasks, applied)
        self.assertEqual(applied, [])


if __name__ == '__main__':
    unittest.main()
