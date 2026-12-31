"""The Kubernetes probe uses the health port of the exported engine when it is on."""
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = ROOT / 'CICD' / 'kubernetes' / 'healthcheck.py'


class HealthPortProbeTest(unittest.TestCase):
    def setUp(self):
        self.answers, self.asked = {'/live': 200, '/ready': 200, '/own': 200}, []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                test.asked.append(self.path)
                self.send_response(test.answers.get(self.path, 404))
                self.end_headers()

            def log_message(self, *_):
                pass

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = str(self.server.server_port)

    def probe(self, *arguments, **settings):
        environment = {key: value for key, value in os.environ.items() if not key.startswith('MINA_')}
        return subprocess.run([sys.executable, '-I', str(PROBE), *arguments], env={**environment, **settings}).returncode

    def test_ready_and_live_are_different_questions(self):
        self.answers['/ready'] = 503  # still starting, or draining before it stops
        self.assertEqual(self.probe(MINA_HEALTH_PORT=self.port), 1)
        self.assertEqual(self.probe('live', MINA_HEALTH_PORT=self.port), 0)
        self.assertEqual(self.asked, ['/ready', '/live'])

    def test_wildcard_host_is_asked_on_loopback(self):
        self.assertEqual(self.probe(MINA_HEALTH_PORT=self.port, MINA_HEALTH_HOST='0.0.0.0'), 0)

    def test_the_route_of_the_application_wins_for_readiness_only(self):
        own = {'MINA_CICD_HEALTH_URL': f'http://127.0.0.1:{self.port}/own', 'MINA_HEALTH_PORT': self.port}
        self.assertEqual(self.probe(**own), 0)
        self.answers['/own'] = 500
        self.assertEqual(self.probe(**own), 1)
        self.assertEqual(self.probe('live', **own), 0)

    def test_without_the_health_port_nothing_changes(self):
        self.answers['/own'] = 500
        own = {'MINA_CICD_HEALTH_URL': f'http://127.0.0.1:{self.port}/own'}
        self.assertEqual(self.probe('live', **own), 1)
        self.assertEqual(self.probe('live', MINA_CICD_HEALTH_TCP_PORT=self.port), 0)


if __name__ == '__main__':
    unittest.main()
