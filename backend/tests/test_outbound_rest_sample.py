"""The Outbound REST Client sample calls a real server and maps its response."""
import asyncio
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from backend.app.models import Project
from backend.app.runtime import WorkflowRuntime

SAMPLE = Path(__file__).parents[2] / 'frontend/public/samples/outbound-rest-client.json'


class Orders(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({'path': self.path, 'total': 5}).encode()
        self.send_response(200)
        self.send_header('content-type', 'application/json')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class OutboundRestSample(unittest.TestCase):
    def test_order_is_requested_by_id_and_mapped(self):
        server = HTTPServer(('127.0.0.1', 0), Orders)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        project = Project.model_validate(json.loads(SAMPLE.read_text(encoding='utf-8')))
        result = asyncio.run(WorkflowRuntime().run(
            project.tasks[0], {'orderId': 'A-7'}, {item.id: item for item in project.resources},
            {'connections.partnerApi.baseUrl': f'http://127.0.0.1:{server.server_port}'}, project=project))
        self.assertEqual(result.status, 'completed')
        self.assertEqual(result.output, {'response': {'order': {'path': '/orders/A-7', 'total': 5}, 'statusCode': 200}})


if __name__ == '__main__':
    unittest.main()
