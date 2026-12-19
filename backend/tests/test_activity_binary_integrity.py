"""End-to-end binary mapping and provider-boundary regression checks."""
import asyncio
import importlib.util
import io
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app import event_contracts, platform_connectors
from app.faults import MinaFault
from app.models import Activity
from app.runtime import WorkflowRuntime
from backend.tests import test_python_mapper_parity as parity


class BinaryIntegrity(unittest.TestCase):
    def test_empty_file_is_empty_in_run_debug_and_engine(self):
        check = parity.PythonMapperParityTests()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'empty.bin'
            project = check.project(input_mappings={'result.size': '${last.fileInfo.size}'})
            task = project['tasks'][0]
            task['activities'].insert(1, dict(id='Write', name='Write', type='file', config={
                'operation': 'write', 'path': str(path), 'overwrite': True,
                'inputMappings': {'binaryContent': '${input.binary}'}}))
            task['transitions'] = [dict(id='a', source='Start', target='Write'),
                                   dict(id='b', source='Write', target='End')]
            payload = {'binary': '', 'other': 'must never appear in file'}
            check.assert_studio(project, payload, {'size': 0})
            check.assert_exports(project, payload, {'size': 0}, test_zip=True)
            self.assertEqual(path.read_bytes(), b'')

    def test_missing_direct_binary_input_is_not_an_empty_upload(self):
        runtime = WorkflowRuntime()
        with tempfile.TemporaryDirectory() as directory, patch.object(platform_connectors, '_aws') as sdk:
            path = Path(directory) / 'existing'
            path.write_bytes(b'original')
            for kind, op, field in [('basic', 's3_put', 'contentBase64'), ('file', 'write', 'binaryContent')]:
                activity = Activity(id='a', type=kind, name='Upload', config={
                    'operation': op, 'path': str(path), 'overwrite': True, 'bucket': 'demo', 'objectKey': 'a',
                    'inputMappings': {field: '${input.binary}'}})
                for request in [{}, {'binary': None}]:
                    ctx = dict(input=request, last='previous', properties={}, vars={}, context={})
                    with self.assertRaisesRegex(MinaFault, 'missing binary input'):
                        asyncio.run(runtime.execute(activity, ctx))
            sdk.assert_not_called()
            self.assertEqual(path.read_bytes(), b'original')

    def test_s3_uses_binary_data_and_write_protection(self):
        client = MagicMock()
        cfg = dict(bucket='demo', objectKey='a')
        with patch.object(platform_connectors, '_aws', return_value=client):
            for flag in [True, 'true', ' YES ', '1']:
                platform_connectors.execute('s3_put', dict(cfg, ifAbsent=flag), b'\x00\xff')
                client.put_object.assert_called_with(Bucket='demo', Key='a', Body=b'\x00\xff', IfNoneMatch='*')
            platform_connectors.execute('s3_put', dict(cfg, ifAbsent='false', contentBase64=''), 'old')
            client.put_object.assert_called_with(Bucket='demo', Key='a', Body=b'')
            client.put_object.reset_mock()
            for invalid in [dict(ifAbsent='invalid'), dict(maxBytes=1.5), dict(maxBytes=True),
                            dict(maxBytes=1, contentBase64='YWJj')]:
                with self.assertRaises(ValueError):
                    platform_connectors.execute('s3_put', {**cfg, **invalid}, 'x')
            client.put_object.assert_not_called()

    def test_s3_partial_reads_and_cleanup(self):
        class ShortReads(io.BytesIO):
            def read(self, n):
                return super().read(min(1, n))

        client = MagicMock()
        cfg = dict(bucket='demo', objectKey='a', maxBytes=3)
        with patch.object(platform_connectors, '_aws', return_value=client):
            for data, size in [(b'abc', 3), (b'ab', 3), (b'abcd', 4), (b'abcd', None)]:
                stream = ShortReads(data)
                client.get_object.return_value = {'Body': stream, 'ContentLength': size}
                if data == b'abc':
                    result = platform_connectors.execute('s3_get', cfg, None)
                    self.assertEqual(result['contentBase64'], 'YWJj')
                else:
                    with self.assertRaises(ValueError):
                        platform_connectors.execute('s3_get', cfg, None)
                self.assertTrue(stream.closed)
            self.assertEqual(client.close.call_count, 4)

    def test_cloud_event_roundtrip_and_invalid_inputs(self):
        cfg = {'eventAttributes': {'type': 'order', 'source': '/orders'}}
        for value, encoded in [(b'', ''), (b'\x00\xff', 'AP8=')]:
            event = event_contracts.execute('cloudevent_encode', cfg, value)
            self.assertNotIn('data', event)
            self.assertEqual(event['data_base64'], encoded)
            wire = json.dumps(event).encode()
            self.assertEqual(event_contracts.execute('cloudevent_decode', {}, wire), event)
        with self.assertRaises(ValueError):
            event_contracts.execute('cloudevent_decode', {}, dict(event, time='2026-01-01T00:00:00+00:60'))
        with self.assertRaises(ValueError):
            event_contracts.execute('cloudevent_decode', {}, json.dumps({'specversion': '1.0',
                'id': 'a', 'type': 'b', 'source': '/orders', 'data': float('nan')}))

    @unittest.skipUnless(importlib.util.find_spec('boto3'), 'AWS SDK unavailable')
    def test_real_sdk_s3_upload_and_read_against_loopback(self):
        requests = []

        class Endpoint(BaseHTTPRequestHandler):
            def do_PUT(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                requests.append((self.path, self.headers.get('If-None-Match'), body))
                self.send_response(200)
                self.send_header('Content-Length', '0')
                self.end_headers()

            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Length', '2')
                self.end_headers()
                self.wfile.write(requests[-1][2])

            def log_message(self, *_args):
                pass

        with tempfile.TemporaryDirectory() as home, ThreadingHTTPServer(('127.0.0.1', 0), Endpoint) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(worker.join, 5)
            try:
                endpoint = f'http://127.0.0.1:{server.server_port}'
                (Path(home) / 'config').write_text('[default]\nregion = us-east-1\n')
                with patch.dict(os.environ, {
                    'AWS_ACCESS_KEY_ID': 'local', 'AWS_SECRET_ACCESS_KEY': 'local',
                    'AWS_DEFAULT_REGION': 'us-east-1', 'AWS_ENDPOINT_URL_S3': endpoint,
                    'AWS_IGNORE_CONFIGURED_ENDPOINT_URLS': 'false', 'AWS_EC2_METADATA_DISABLED': 'true',
                    'AWS_PROFILE': 'default', 'AWS_CONFIG_FILE': str(Path(home) / 'config'),
                    'AWS_SHARED_CREDENTIALS_FILE': str(Path(home) / 'credentials'), 'NO_PROXY': '127.0.0.1'
                }):
                    check = parity.PythonMapperParityTests()
                    project = check.project(input_mappings={'result.binary': '${last.contentBase64}'})
                    task = project['tasks'][0]
                    cfg = dict(bucket='demo', objectKey='item')
                    task['activities'][1:1] = [
                        dict(id='Put', name='Put', type='basic', config=dict(cfg, operation='s3_put',
                             ifAbsent='true', inputMappings={'contentBase64': '${input.binary}'})),
                        dict(id='Get', name='Get', type='basic', config=dict(cfg, operation='s3_get'))]
                    task['transitions'] = [dict(id=str(i), source=a['id'], target=b['id'])
                                           for i, (a, b) in enumerate(zip(task['activities'], task['activities'][1:]))]
                    check.assert_studio(project, {'binary': 'AP8='}, {'binary': 'AP8='})
                    check.assert_exports(project, {'binary': 'AP8='}, {'binary': 'AP8='}, test_zip=True)
                    self.assertEqual(requests, [('/demo/item', '*', bytes([0, 255]))] * 4)
            finally:
                server.shutdown()
