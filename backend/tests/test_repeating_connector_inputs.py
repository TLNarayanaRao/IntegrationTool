"""Exercise repeating activity inputs against local protocol witnesses and packaged runtimes."""
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import product
from pathlib import Path
import inspect
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from app import sap
from app.raw_python import engine_python_files, raw_python_files
from tests import test_python_mapper_parity as parity_tests


def loop(source, **config):
    return {'$rule': 'for-each', 'source': source, **config}


def flow(kind, config, results):
    project = parity_tests.PythonMapperParityTests().project(input_mappings=results)
    task = project['tasks'][0]
    task['activities'].insert(1, dict(id='Probe', name='Probe', type=kind, config=config))
    task['transitions'] = [dict(id='first', source='Start', target='Probe'),
                           dict(id='last', source='Probe', target='End')]
    return project


@contextmanager
def listening(server, run, stop):
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        stop()
        thread.join(timeout=5)


class HTTPWitness(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, content_type, body):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        header_values = self.headers.get_all('X-Repeat', [])
        if self.headers.get('Accept') != 'text/event-stream':
            self.send_error(400)
            return
        data = ('id: ' + self.headers.get('Last-Event-ID', '') + '\n' +
                ''.join('data: ' + value + '\n' for value in header_values) + '\n').encode()
        self.reply('text/event-stream', data)

    def do_POST(self):
        if self.headers.get('Transfer-Encoding') == 'chunked':
            body = bytearray()
            while size := int(self.rfile.readline().strip(), 16):
                body.extend(self.rfile.read(size))
                self.rfile.read(2)
            self.rfile.readline()
        else:
            body = self.rfile.read(int(self.headers['Content-Length']))
        mime = BytesParser(policy=policy.default).parsebytes(
            b'Content-Type: ' + self.headers['Content-Type'].encode() + b'\r\n\r\n' + body)

        def inspect(part):
            if part.is_multipart():
                data = [inspect(child) for child in part.iter_parts()]
            else:
                data = part.get_payload(decode=True).decode('utf-8')
            return {'id': part.get('Content-ID'), 'data': data}
        self.reply('application/json', json.dumps([inspect(part) for part in mime.iter_parts()]).encode())


class RFCWitness:
    """Replace the licensed worker process at the adapter boundary."""
    class process:
        @staticmethod
        def poll():
            return None

    def close(self):
        pass

    def request(self, action, values, timeout):
        assert action == 'call' and values['functionName'] == 'RFC_READ_TABLE'
        assert values['argument.QUERY_TABLE'] == 'QA_REPEAT'
        fields = [value for key, value in values.items() if key.startswith('readTable.FIELDS.')]
        options = [value for key, value in values.items() if key.startswith('readTable.OPTIONS.')]
        assert fields == ['CLIENT', 'LABEL'], fields
        assert options == ["CLIENT = '100'", "OR CLIENT = '200'"], options
        return {'tables': {
            'FIELDS': [{'FIELDNAME': field} for field in fields],
            'DATA': [{'WA': '100|first'}, {'WA': '200|second'}],
        }}


class RepeatingConnectorInputsTests(unittest.TestCase):
    def verify(self, project, data, expected):
        parity = parity_tests.PythonMapperParityTests()
        parity.assert_studio(project, data, expected)
        parity.assert_exports(project, data, expected, test_zip=True)

    def header_mappings(self):
        header = 'RestInputRequest.CustomHeaders'
        return {header: loop('${input.tags}'), header + '.name': '"X-Repeat"',
                header + '.value': 'concat(position(), ":", .)'}

    def test_sse_preserves_repeated_headers_and_resume_id_in_all_modes(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), HTTPWitness) as witness:
            port = witness.server_address[1]
            project = flow('http', {'operation': 'sse_read', 'url': f'http://127.0.0.1:{port}/events',
                'inputMappings': {**self.header_mappings(), 'RestInputRequest.Config.lastEventId': '"cursor-4"'}},
                {'events': '${Probe.events}', 'count': '${Probe.eventCount}'})
            expected = {'events': [{'event': 'message', 'id': 'cursor-4', 'retryMs': None, 'data': '1:one\n2:two'}], 'count': 1}
            with listening(witness, witness.serve_forever, witness.shutdown):
                self.verify(project, {'tags': ['one', 'two']}, expected)

    def test_websocket_preserves_repeated_handshake_headers_and_message_in_all_modes(self):
        from websockets.sync.server import serve

        def echo(connection):
            headers = connection.request.headers.get_all('X-Repeat')
            connection.send(json.dumps({'headers': headers, 'message': connection.recv(timeout=5)}))

        with serve(echo, '127.0.0.1', 0) as witness:
            port = witness.socket.getsockname()[1]
            project = flow('http', {'operation': 'websocket_exchange', 'url': f'ws://127.0.0.1:{port}/echo',
                'inputMappings': {**self.header_mappings(), 'RestInputRequest.Config.RequestBody': '"hello"'}},
                {'message': 'jsonParse(${Probe.events.0.data})', 'count': '${Probe.eventCount}'})
            with listening(witness, witness.serve_forever, witness.shutdown):
                self.verify(project, {'tags': ['one', 'two']},
                            {'message': {'headers': ['1:one', '2:two'], 'message': 'hello'}, 'count': 1})

    def test_http_and_rest_send_nested_repeating_mime_parts_in_all_modes(self):
        root = 'RestInputRequest.mimeEnvelopeElement.mimePart'
        children = root + '.mimeEnvelopeElement.mimePart'
        bindings = {
            root: loop('${input.groups}'),
            root + '.mimeHeaders.content-id': 'concat("<", ./key, ">")',
            children: loop('./parts'),
            children + '.mimeHeaders.content-id': 'concat("<", ../key, "-", position(), ">")',
            children + '.textContent': 'current()',
        }
        payload = {'groups': [{'key': 'a', 'parts': ['first', 'second']}, {'key': 'b', 'parts': ['third']}]}
        expected = {'parts': [
            {'id': '<a>', 'data': [{'id': '<a-1>', 'data': 'first'}, {'id': '<a-2>', 'data': 'second'}]},
            {'id': '<b>', 'data': [{'id': '<b-1>', 'data': 'third'}]},
        ], 'status': 200}
        with ThreadingHTTPServer(('127.0.0.1', 0), HTTPWitness) as witness:
            port = witness.server_address[1]
            with listening(witness, witness.serve_forever, witness.shutdown):
                for (kind, operation), streaming in product([('http', 'request'), ('rest', 'invoke')], [False, True]):
                    with self.subTest(kind=kind, streaming=streaming):
                        project = flow(kind, {'operation': operation, 'url': f'http://127.0.0.1:{port}/parts',
                            'method': 'POST', 'streamRequest': streaming, 'inputMappings': bindings},
                            {'parts': '${Probe.body}', 'status': '${Probe.statusCode}'})
                        self.verify(project, payload, expected)

    def test_sap_read_table_sends_repeating_fields_and_options_in_all_modes(self):
        project = flow('sap', {'operation': 'read_table', 'resourceId': 'rfc', 'tableName': 'QA_REPEAT',
            'inputMappings': {'fields': loop('${input.fieldNames}', itemExpression='upperCase(.)'),
                'where': loop('${input.clients}', itemExpression='concat(ifThenElse(deepEqual(position(), 1), "", "OR "), "CLIENT = \'", current(), "\'")')}},
            {'rows': '${Probe.rows}', 'count': '${Probe.rowCount}'})
        project['resources'] = [dict(id='rfc', name='Local-RFC-Witness', type='sap',
                                     config={'mode': 'external', 'outboundWorkerCount': 1,
                                             'client': '100', 'username': 'fixture', 'password': 'fixture',
                                             'applicationServerHost': '127.0.0.1', 'systemNumber': '00'})]
        payload = {'fieldNames': ['client', 'label'], 'clients': ['100', '200']}
        expected = {'rows': [{'CLIENT': '100', 'LABEL': 'first'}, {'CLIENT': '200', 'LABEL': 'second'}], 'count': 2}
        with patch.object(sap, 'start_sap_worker', return_value=RFCWitness()):
            parity_tests.PythonMapperParityTests().assert_studio(project, payload, expected)
        for compiler, adapter in [(raw_python_files, 'application.native.sap'), (engine_python_files, 'application.engine.sap')]:
            with self.subTest(archive=compiler.__name__), tempfile.TemporaryDirectory() as directory:
                archive = Path(directory, 'sap-repeat.pympkg')
                with ZipFile(archive, 'w') as output:
                    for name, data in compiler(project, {'local': []}).items():
                        output.writestr(name, data)
                script = """import importlib, runpy, sys
sys.path.insert(0, sys.argv[1])
adapter = importlib.import_module(sys.argv[2])
fixture = runpy.run_path(sys.argv[3])['RFCWitness']
adapter.start_sap_worker = lambda *args: fixture()
sys.argv = [sys.argv[1], '--task', 'main', '--input', sys.argv[4]]
from application.main import main
raise SystemExit(main())
"""
                # Import only the witness class inside each packaged runtime.
                source = Path(directory, 'rfc_witness.py')
                source.write_text(inspect.getsource(RFCWitness), encoding='utf-8')
                result = subprocess.run([sys.executable, '-c', script, str(archive), adapter, str(source), json.dumps(payload)],
                                        cwd=directory, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertEqual(json.loads(result.stdout), expected)

    def test_confirm_settles_two_mapped_handles_in_all_modes(self):
        handles = 'jsonParse(concat(\'["\', ${ReadOne.ackId}, \'","\', ${ReadTwo.ackId}, \'"]\'))'
        project = flow('confirm', {'inputMappings': {'ackIds': loop(handles, itemExpression='.')}},
                       {'count': '${Probe.count}', 'confirmed': '${Probe.confirmed}'})
        project['resources'] = [dict(id='broker', name='Local-Kafka', type='kafka', config={'mode': 'memory'})]
        task = project['tasks'][0]
        settings = {'topic': 'repeat-confirm-qa', 'resourceId': 'broker'}
        task['activities'][1:1] = [
            dict(id=name, name=name, type='kafka', config={**settings, **config})
            for name, config in [('SendOne', {'operation': 'publish', 'message': 'one'}),
                                 ('SendTwo', {'operation': 'publish', 'message': 'two'}),
                                 ('ReadOne', {'operation': 'receive', 'confirmOnSuccess': True, 'acknowledgeMode': 'Manual'}),
                                 ('ReadTwo', {'operation': 'receive', 'confirmOnSuccess': True, 'acknowledgeMode': 'Manual'})]
        ]
        task['transitions'] = [dict(id=f'next-{i}', source=a['id'], target=b['id'])
                               for i, (a, b) in enumerate(zip(task['activities'], task['activities'][1:]))]
        self.verify(project, {}, {'count': 2, 'confirmed': True})

    def test_snowflake_mock_write_operations_receive_repeated_records_in_all_modes(self):
        for operation in ('insert', 'update', 'delete', 'bulk_load'):
            with self.subTest(operation=operation):
                affected = '${Probe.loadResults.0.ROWS_LOADED}' if operation == 'bulk_load' else '${Probe.rowsAffected}'
                project = flow('snowflake', {'operation': operation, 'resourceId': 'warehouse', 'entity': 'QA_REPEAT',
                    'inputMappings': {'records': loop('${input.rows}'), 'records.ID': 'position()',
                                      'records.LABEL': 'current()'}}, {'count': affected, 'operation': '"' + operation + '"'})
                project['resources'] = [dict(id='warehouse', name='Local-Warehouse', type='snowflake', config={'mode': 'mock'})]
                self.verify(project, {'rows': ['first', 'second']}, {'count': 2, 'operation': operation})
