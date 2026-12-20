"""GraphQL-over-HTTP servers report request errors with HTTP 4xx and a GraphQL error body.

Those must surface as GRAPHQL_ERROR with the server's messages, not as a bare
"HTTP response status 400". Non-GraphQL error responses and transient statuses
keep their HTTP_* faults so retry rules still apply.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.graphql_connector import execute


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        query = json.loads(self.rfile.read(int(self.headers['content-length'])))['query']
        content_type = 'application/graphql-response+json'
        if 'badQuery' in query:
            status, body = 400, {'errors': [{'message': 'Cannot query field "x" on type "Query".',
                                              'extensions': {'code': 'GRAPHQL_VALIDATION_FAILED'}}]}
        elif 'login' in query:
            status, body, content_type = 401, '<html>sign in</html>', 'text/html'
        elif 'busy' in query:
            status, body = 503, {'errors': [{'message': 'overloaded'}]}
        else:
            status, body = 200, {'data': {'ok': True}}
        payload = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(status)
        self.send_header('content-type', content_type)
        self.send_header('content-length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class GraphQLStatusTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/graphql'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def invoke(self, query):
        return execute('graphql_invoke', {'url': self.url, 'query': query})

    def test_400_with_graphql_errors_is_a_graphql_error(self):
        with self.assertRaises(Exception) as raised:
            self.invoke('{ badQuery }')
        error = raised.exception
        self.assertEqual(error.fault_type, 'GRAPHQL_ERROR')
        self.assertEqual(error.code, 'GRAPHQL_VALIDATION_FAILED')
        self.assertIn('Cannot query field', str(error))
        self.assertEqual(error.details['statusCode'], 400)

    def test_non_graphql_error_response_keeps_http_fault(self):
        with self.assertRaises(Exception) as raised:
            self.invoke('{ login }')
        self.assertEqual(raised.exception.fault_type, 'HTTP_CLIENT_ERROR')
        self.assertEqual(raised.exception.code, '401')

    def test_transient_status_keeps_http_fault(self):
        with self.assertRaises(Exception) as raised:
            self.invoke('{ busy }')
        self.assertEqual(raised.exception.fault_type, 'HTTP_SERVER_ERROR')

    def test_success(self):
        self.assertEqual(self.invoke('{ ok }')['data'], {'ok': True})


if __name__ == '__main__':
    unittest.main()
