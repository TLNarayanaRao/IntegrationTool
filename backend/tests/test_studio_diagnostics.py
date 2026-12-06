import os
import smtplib
import ssl
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.studio_diagnostics import Diagnostics, load_settings, send_report


CONFIG = """[diagnostics]
enabled = true
recipient = reports@example.com
sender = studio@example.com
smtp_host = smtp.example.com
smtp_security = starttls
report_interval_minutes = 15
"""


class StudioDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / 'diagnostics.ini'

    def configured(self):
        self.config.write_text(CONFIG, encoding='utf-8')
        reporter = Diagnostics(self.root)
        reporter.configure()
        return reporter

    def test_default_off_collects_and_persists_nothing(self):
        reporter = Diagnostics(self.root)
        reporter.configure()
        reporter.count('studio.opened')
        reporter.observe_logs([{'level': 'ERROR', 'message': 'customer data'}])
        reporter.flush(now=0)
        self.assertEqual(reporter.status, 'disabled')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_only_allowlisted_aggregate_fields_leave_the_host(self):
        reporter = self.configured()
        reporter.count('studio.opened')
        reporter.count('file:///private/customer/user.txt')
        reporter.observe_logs([
            {'kind': 'activity', 'level': 'ERROR', 'activityType': 'kafka', 'durationMs': 195,
             'message': 'private error', 'project': 'secret name', 'payload': 'secret data', 'traceback': 'secret stack'},
            {'kind': 'private category', 'level': 'WARN', 'activityType': 'private connector', 'durationMs': 15},
        ])
        relay = MagicMock()
        relay.__enter__.return_value = relay
        with patch('app.studio_diagnostics.smtplib.SMTP', return_value=relay) as connect:
            reporter.flush(now=0)
            relay.send_message.assert_not_called()
            reporter.flush(now=900)
            relay.send_message.assert_called_once()
        self.assertEqual(reporter.status, 'sent')
        self.assertEqual(connect.call_args.args[:2], ('smtp.example.com', 587))
        self.assertEqual(relay.method_calls[0][0], 'starttls')
        context = relay.starttls.call_args.kwargs['context']
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        message = relay.send_message.call_args.args[0]
        self.assertEqual(str(message['To']), 'reports@example.com')
        content = message.get_content()
        for line in ('studio.opened: 1', 'activity.kafka.under_1s: 1', 'activity.kafka.failed: 1',
                     'logs.activity.error: 1', 'logs.other.warning: 1'):
            self.assertIn(line, content)
        for value in ('private', 'secret', 'customer', 'reports@example.com'):
            self.assertNotIn(value, content)

    def test_retry_and_restart_preserve_counters_without_repeating_success(self):
        reporter = self.configured()
        reporter.count('studio.render_error')
        reporter.flush(now=0, deliver=False)
        reporter = self.configured()
        reporter.count('studio.render_error')
        with patch('app.studio_diagnostics.send_report', side_effect=[smtplib.SMTPServerDisconnected(), None]) as send:
            reporter.flush(now=900)
            self.assertEqual(reporter.status, 'delivery_retry')
            reporter.flush(now=1199)
            self.assertEqual(send.call_count, 1)
            reporter.flush(now=1200)
            reporter.flush(now=2100)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(send.call_args.args[1], {'studio.render_error': 2})

    def test_recipient_change_does_not_forward_previously_queued_counters(self):
        reporter = self.configured()
        reporter.count('studio.opened')
        reporter.flush(now=0, deliver=False)
        self.config.write_text(CONFIG.replace('reports@example.com', 'new@example.com'), encoding='utf-8')
        reporter.configure()
        reporter.count('studio.script_error')
        with patch('app.studio_diagnostics.send_report') as send:
            reporter.flush(now=1)
            reporter.flush(now=901)
        self.assertEqual(send.call_args.args[0].recipient, 'new@example.com')
        self.assertEqual(send.call_args.args[1], {'studio.script_error': 1})

    def test_smtp_tls_authentication_and_invalid_settings(self):
        self.config.write_text(CONFIG.replace('starttls', 'tls') + 'smtp_username = report-user\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'SMTP_PASSWORD'):
            load_settings(self.config, {})
        settings = load_settings(self.config, {'MINA_DIAGNOSTICS_SMTP_PASSWORD': 'fixture-secret'})
        relay = MagicMock()
        relay.__enter__.return_value = relay
        with patch('app.studio_diagnostics.smtplib.SMTP_SSL', return_value=relay) as connect:
            send_report(settings, {'studio.opened': 1})
        self.assertEqual(connect.call_args.args[:2], ('smtp.example.com', 465))
        relay.login.assert_called_once_with('report-user', 'fixture-secret')
        self.assertNotIn('fixture-secret', relay.send_message.call_args.args[0].get_content())
        self.config.write_text(CONFIG.replace('reports@example.com', 'reports@example.com,other@example.com'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'one recipient'):
            load_settings(self.config, {})

    def test_api_accepts_only_small_same_origin_event_names(self):
        reporter = self.configured()
        with patch('app.main.diagnostics', reporter), patch.dict(os.environ, {'MINA_DIAGNOSTICS_CONFIG': str(self.config)}), TestClient(app) as client:
            response = client.get('/api/studio-diagnostics')
            self.assertEqual(response.json(), {'enabled': True, 'status': 'ready'})
            self.assertEqual(client.post('/api/studio-diagnostics/events', json='studio.opened').status_code, 204)
            self.assertEqual(client.post('/api/studio-diagnostics/events', json={'error': 'private text'}).status_code, 400)
            self.assertEqual(client.post('/api/studio-diagnostics/events', json='x' * 129).status_code, 413)
            self.assertEqual(client.post('/api/studio-diagnostics/events', json='studio.opened',
                                         headers={'sec-fetch-site': 'cross-site'}).status_code, 403)
        with patch('app.studio_diagnostics.send_report') as send:
            reporter.flush(now=4_000_000_000)
        self.assertEqual(send.call_args.args[1], {'studio.opened': 1})
