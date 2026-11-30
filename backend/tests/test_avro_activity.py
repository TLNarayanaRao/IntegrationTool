import asyncio
import base64
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import fastavro

from app.data_formats import DataFormats
from app.debugger import DebugManager
from app.faults import MinaFault
from app.models import Project
from app.raw_python import engine_python_files, raw_python_files
from app.runtime import WorkflowRuntime
from app.schema_import import import_schema_document


WRITER_SCHEMA = {
    'type': 'record', 'name': 'Order',
    'fields': [{'name': 'id', 'type': 'long'}, {'name': 'items', 'type': {'type': 'array', 'items': 'string'}}],
}
READER_SCHEMA = {**WRITER_SCHEMA, 'fields': [*WRITER_SCHEMA['fields'], {'name': 'priority', 'type': 'int', 'default': 0}]}
RECORDS = [{'id': 42, 'items': ['pencil', 'notebook']}, {'id': 43, 'items': []}]


class AvroActivityTests(unittest.TestCase):
    def test_standard_container_interop_and_reader_defaults(self):
        formats = DataFormats()
        rendered = formats.run_format('avro', 'render', {'avroSchema': json.dumps(WRITER_SCHEMA), 'avroCodec': 'deflate'}, {'last': RECORDS})
        binary = base64.b64decode(rendered['avroBytes'])
        self.assertEqual(rendered['byteCount'], len(binary))
        self.assertEqual(binary[:4], b'Obj\x01')
        with BytesIO(binary) as stream:
            reader = fastavro.reader(stream)
            self.assertEqual(reader.codec, 'deflate')
            self.assertEqual(list(reader), RECORDS)
        with BytesIO() as witness:
            fastavro.writer(witness, WRITER_SCHEMA, RECORDS)
            parsed = formats.run_format('avro', 'parse', {'avroReaderSchema': READER_SCHEMA}, {'last': {'content': witness.getvalue()}})
        self.assertEqual(parsed, {'value': [{**record, 'priority': 0} for record in RECORDS], 'recordCount': 2})

    def test_datum_and_invalid_inputs(self):
        formats = DataFormats()
        config = {'avroMode': 'datum', 'avroSchema': 'long'}
        rendered = formats.run_format('avro', 'render', config, {'last': -42})
        parsed = formats.run_format('avro', 'parse', config, {'last': rendered})
        self.assertEqual(parsed, {'value': -42, 'recordCount': 1})
        for operation, settings, value, fault in (
            ('parse', config, b'\x01\x00', 'AvroParseException'),
            ('parse', {}, 'not base64', 'AvroParseException'),
            ('parse', {'avroMode': 'datum'}, rendered, 'AvroParseException'),
            ('render', {'avroSchema': 'unknown'}, [], 'AvroRenderException'),
            ('render', {'avroSchema': WRITER_SCHEMA}, {'id': 42}, 'AvroRenderException'),
        ):
            with self.subTest(operation=operation, settings=settings), self.assertRaises(MinaFault) as raised:
                formats.run_format('avro', operation, settings, {'last': value})
            self.assertEqual(raised.exception.fault_type, fault)

    def test_studio_text_roundtrips_as_avro_bytes_and_logical_types(self):
        schema = {'type': 'record', 'name': 'Attachment', 'fields': [
            {'name': 'bytes', 'type': ['null', 'bytes']},
            {'name': 'day', 'type': {'type': 'int', 'logicalType': 'date'}},
            {'name': 'total', 'type': {'type': 'bytes', 'logicalType': 'decimal', 'precision': 8, 'scale': 2}},
        ]}
        record = {'bytes': 'AP8=', 'day': '2026-11-27', 'total': '12.34'}
        formats = DataFormats()
        encoded = formats.run_format('avro', 'render', {'avroSchema': schema}, {'last': record})
        parsed = formats.run_format('avro', 'parse', {}, {'last': encoded})
        self.assertEqual(parsed, {'value': [record], 'recordCount': 1})

    def test_single_object_header_rejects_an_invalid_marker_or_writer_schema(self):
        formats = DataFormats()
        settings = {'avroMode': 'single-object', 'avroSchema': 'long'}
        result = formats.run_format('avro', 'render', settings, {'last': 12})
        body = base64.b64decode(result['avroBytes'])
        self.assertEqual(body[:2], b'\xc3\x01')
        self.assertEqual(body[2:10], bytes.fromhex('b71df49344e154d0'))
        self.assertEqual(body[10:], b'\x18')
        for schema, data in (('int', body), ('long', b'\0' + body[1:])):
            with self.assertRaisesRegex(MinaFault, 'writer schema fingerprint'):
                formats.run_format('avro', 'parse', {**settings, 'avroSchema': schema}, {'last': data})

    def test_mapped_roundtrip_run_debug_and_both_archives(self):
        writer = import_schema_document(json.dumps(WRITER_SCHEMA).encode(), 'Writer.avsc')
        reader = import_schema_document(json.dumps(READER_SCHEMA).encode(), 'Reader.avsc')
        activities = [
            dict(id='start', name='Start', type='start', config={}),
            dict(id='render', name='Render-Avro', type='avro', config={'operation': 'render', 'avroSchemaId': writer['id'], 'inputMappings': {
                'value': '${input.records}', 'avroCodec': '${input.codec}',
            }}),
            dict(id='parse', name='Parse-Avro', type='avro', config={'operation': 'parse', 'avroReaderSchemaId': reader['id'], 'inputMappings': {
                'avroBytes': '${last.avroBytes}',
            }}),
            dict(id='end', name='End', type='end', config={'inputMappings': {'result': '${last}'}}),
        ]
        transitions = [dict(id=f't{index}', source=a['id'], target=b['id'], type='success')
                       for index, (a, b) in enumerate(zip(activities, activities[1:]))]
        project = {'id': 'avro-qa', 'name': 'Avro-QA', 'resources': [], 'schemas': [writer, reader], 'tasks': [
            {'id': 'avro', 'name': 'Round-Trip', 'kind': 'subtask', 'activities': activities, 'transitions': transitions},
        ]}
        payload = {'records': RECORDS, 'codec': 'deflate'}
        expected = {'value': [{**record, 'priority': 0} for record in RECORDS], 'recordCount': 2}

        async def exercise():
            model = Project.model_validate(project)
            runtime = WorkflowRuntime()
            run = await runtime.run(model.tasks[0], payload, project=model)
            self.assertEqual((run.status, run.output), ('completed', expected), run.logs)
            debugger = DebugManager(runtime)
            session = debugger.start(model, 'avro', payload, {}, {}, [], pause_on_error=False)['sessionId']
            debug = await debugger.action(session, 'continue')
            self.assertEqual((debug['status'], debug['output']), ('completed', expected), debug['logs'])

        asyncio.run(exercise())
        for export in (engine_python_files, raw_python_files):
            with self.subTest(export=export.__name__), TemporaryDirectory() as folder:
                files = export(project, {'local': []})
                self.assertIn('fastavro', files['legal/DEPENDENCIES.json'].decode())
                if export is raw_python_files:
                    archive = Path(folder, 'avro.pympkg')
                    with ZipFile(archive, 'w') as destination:
                        for name, content in files.items():
                            destination.writestr(name, content)
                    command = [str(archive)]
                else:
                    for name, content in files.items():
                        target = Path(folder, name)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(content)
                    command = ['-m', 'application.main']
                result = subprocess.run([sys.executable, *command, '--task', 'avro', '--input', json.dumps(payload)],
                                        cwd=folder, capture_output=True, text=True, timeout=75)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)
