import asyncio
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from lxml import etree

from app.data_formats import DataFormats
from app.debugger import DebugManager
from app.faults import MinaFault
from app.main import app
from app.models import Project
from app.raw_python import engine_python_files, raw_python_files
from app.runtime import WorkflowRuntime
from app.schema_import import activity_schema_document, import_schema_document


class SchemaImportTests(unittest.TestCase):
    def test_upload_preserves_schema_and_infers_all_json_array_items(self):
        client = TestClient(app)
        url = '/api/schemas/import-format-assets'
        sample = b'{"orders":[{"id":1,"description":"test"},{"id":2,"sent":true}]}'
        response = client.post(url + '?mode=sample', files={'file': ('Orders.json', sample)})
        self.assertEqual(response.status_code, 200, response.text)
        asset = response.json()['schemas'][0]
        items = json.loads(asset['content'])['properties']['orders']['items']
        self.assertEqual(asset['name'], 'Orders.schema.json')
        self.assertEqual(items['required'], ['id'])
        self.assertEqual(items['properties']['id'], {'type': 'integer'})
        self.assertEqual(items['properties']['sent'], {'type': 'boolean'})
        raw_schema = b'{"type":"string","description":"Order ID"}'
        response = client.post(url, files={'file': ('OrderId.json', raw_schema)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['schemas'][0]['content'], raw_schema.decode())
        for name, body in [('Invalid.avsc', b'{"type":"record","name":"Broken","fields":[{"name":"a","type":"absent"}]}'),
                           ('Invalid.xml', b'<!DOCTYPE order><order/>'), ('Invalid.json', b'{"id":1,"id":2}')]:
            self.assertEqual(client.post(url, files={'file': (name, body)}).status_code, 400)

    def test_xml_sample_schema_preserves_namespace_attributes_and_repeats(self):
        sample = b'<order xmlns="urn:orders" id="01"><item>1</item><item>2</item><plain xmlns="">yes</plain></order>'
        asset = import_schema_document(sample, 'Orders.xml', retain_document=True)
        self.assertEqual(asset['name'], 'Orders.xml')
        contract = activity_schema_document(asset['content'], asset['name'], 'native')
        xsd = etree.XMLSchema(etree.fromstring(contract.encode()))
        self.assertTrue(xsd.validate(etree.fromstring(sample)), str(xsd.error_log))
        project = Project(id='xml-sample', name='XML Sample', schemas=[asset])
        formats = DataFormats()
        parsed = formats.run_format('xml', 'parse', {'schemaId': asset['id'], 'schemaText': contract, 'validateOutput': True},
                                    {'last': sample, 'project': project})
        self.assertIsInstance(parsed['order']['item'], list)
        rendered = formats.run_format('xml', 'render', {'schemaId': asset['id'], 'schemaText': contract, 'validateInput': True},
                                      {'last': parsed, 'project': project})
        self.assertTrue(xsd.validate(etree.fromstring(rendered['xmlString'].encode())), str(xsd.error_log))

    def test_json_file_can_supply_parse_xml_structure(self):
        client = TestClient(app)
        raw = '{"items":[{"id":1},{"id":2}]}'
        response = client.post('/api/schemas/import-format-assets?retain_document=true', files={'file': ('Example.json', raw)})
        self.assertEqual(response.status_code, 200, response.text)
        asset = response.json()['schemas'][0]
        self.assertEqual((asset['name'], asset['content']), ('Example.json', raw))
        response = client.post('/api/schemas/document-contract', json={**asset, 'xml': True})
        self.assertEqual(response.status_code, 200, response.text)
        project = Project(id='json-xml', name='JSON XML', schemas=[asset])
        cfg = {'schemaId': asset['id'], 'schemaText': response.json()['content'], 'validateOutput': True}
        parsed = DataFormats().run_format('xml', 'parse', cfg, {'project': project, 'last': '<root><items><item><id>2</id></item></items></root>'})
        self.assertEqual(parsed['value']['items']['item'], [{'id': '2'}])
        with self.assertRaises(MinaFault):
            DataFormats().run_format('xml', 'parse', cfg, {'project': project, 'last': '<root><items><item><id>invalid</id></item></items></root>'})

    def test_retained_json_sample_keeps_its_kind_through_run_debug_and_exports(self):
        client = TestClient(app)
        uploaded = client.post('/api/schemas/import-format-assets?retain_document=true', files={
            'file': ('Payload.json', '{"original":1}'),
        })
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        asset = {**uploaded.json()['schemas'][0], 'content': '{"type":"string"}'}
        self.assertIs(asset['sample'], True)
        url = '/api/schemas/document-contract'
        native = client.post(url, json=asset)
        self.assertEqual(native.status_code, 200, native.text)
        contract = native.json()['content']
        schema = json.loads(contract)
        self.assertEqual(schema['type'], 'object')
        self.assertEqual(schema['properties']['type'], {'type': 'string'})
        self.assertEqual(client.post(url, json={**asset, 'sample': False}).json()['content'], asset['content'])
        projected = client.post(url, json={**asset, 'xml': True})
        self.assertEqual(projected.status_code, 200, projected.text)
        xsd = etree.XMLSchema(etree.fromstring(projected.json()['content'].encode()))
        xsd.assertValid(etree.fromstring(b'<root><type>string</type></root>'))

        nodes = [
            {'id': 'Start', 'name': 'Start', 'type': 'start'},
            {'id': 'Parse', 'name': 'Parse', 'type': 'json', 'config': {
                'operation': 'parse', 'schemaType': 'Native JSON', 'schemaId': asset['id'], 'schemaText': contract,
                'validateOutput': True, 'inputMappings': {'jsonString': '${input.document}'},
            }},
            {'id': 'Compose', 'name': 'Compose', 'type': 'mapper', 'config': {
                'sourceSchemaId': asset['id'], 'targetSchemaId': asset['id'], 'sourceSchemaText': contract, 'targetSchemaText': contract,
                'mappings': [{'source': '${last.type}', 'target': 'type'}],
            }},
            {'id': 'End', 'name': 'End', 'type': 'end'},
        ]
        self.assert_schema_flow([asset], nodes, {'document': asset['content']}, {'document': '{"type":7}'},
                                lambda output: self.assertEqual(output, {'type': 'string'}))

    def test_xml_file_can_supply_parse_json_structure(self):
        asset = import_schema_document(b'<order><item>A</item><item>B</item></order>', 'Order.xml', retain_document=True)
        snapshot = activity_schema_document(asset['content'], asset['name'], 'native')
        project = Project(id='xml-json', name='XML JSON', schemas=[asset])
        cfg = {'operation': 'parse', 'schemaType': 'XSD', 'schemaId': asset['id'],
               'schemaText': snapshot, 'jsonStyle': 'JSON with Root'}
        parsed = DataFormats().run_format('json', 'parse', cfg, {'project': project, 'last': '{"order":{"item":["A","B"]}}'})
        self.assertEqual(parsed['order'], {'item': ['A', 'B']})

    def test_decoded_xml_asset_with_bom_and_encoding_declaration(self):
        client = TestClient(app)
        document = '\ufeff<?xml version="1.0" encoding="UTF-16"?><order><name>Café</name></order>'
        for xml in (False, True):
            with self.subTest(xml=xml):
                response = client.post('/api/schemas/document-contract', json={
                    'name': 'Order.xml', 'content': document, 'xml': xml,
                })
                self.assertEqual(response.status_code, 200, response.text)
                schema = etree.XMLSchema(etree.fromstring(response.json()['content'].encode('utf-8')))
                schema.assertValid(etree.fromstring(document.encode('utf-16-le')))

        rejected = client.post('/api/schemas/document-contract', json={
            'name': 'Order.xml', 'content': '\ufeff<!DOCTYPE order><order/>', 'xml': True,
        })
        self.assertEqual(rejected.status_code, 400)

    def test_imported_json_contract_drives_datacompose_and_formats(self):
        asset = import_schema_document(b'{"id":42,"name":"Example"}', 'Order.json', retain_document=True)
        contract = activity_schema_document(asset['content'], asset['name'], 'native')
        nodes = [
            {'id': 'Start', 'name': 'Start', 'type': 'start'},
            {'id': 'Parse', 'name': 'Parse', 'type': 'json', 'config': {
                'operation': 'parse', 'schemaType': 'Native JSON', 'schemaId': asset['id'], 'schemaText': contract, 'validateOutput': True,
                'inputMappings': {'jsonString': '${input.document}'},
            }},
            {'id': 'Compose', 'name': 'Compose', 'type': 'mapper', 'config': {
                'sourceSchemaId': asset['id'], 'targetSchemaId': asset['id'], 'sourceSchemaText': contract, 'targetSchemaText': contract,
                'mappings': [{'source': '${last.id}', 'target': 'id'}, {'source': '${last.name}', 'target': 'name'}],
            }},
            {'id': 'Render', 'name': 'Render', 'type': 'json', 'config': {
                'operation': 'render', 'schemaType': 'Native JSON', 'schemaId': asset['id'], 'schemaText': contract, 'validateInput': True,
            }},
            {'id': 'End', 'name': 'End', 'type': 'end'},
        ]
        model = {'id': 7, 'name': 'Mapped'}
        self.assert_schema_flow([asset], nodes, {'document': json.dumps(model)},
                                {'document': '{"id":"invalid","name":"Mapped"}'},
                                lambda output: self.assertEqual(json.loads(output['jsonString']), model))

    def test_xml_document_contract_drives_parse_xml_and_datacompose(self):
        xml = '\ufeff<?xml version="1.0" encoding="UTF-16"?><order><name>Café</name></order>'
        source = {'id': 'input-xml', 'name': 'Order.xml', 'source_path': 'Order.xml', 'content': xml}
        target = import_schema_document(b'{"name":"example"}', 'Order.json', retain_document=True)
        source_contract = activity_schema_document(xml, source['name'], 'xml')
        target_contract = activity_schema_document(target['content'], target['name'], 'native')
        nodes = [
            {'id': 'Start', 'name': 'Start', 'type': 'start'},
            {'id': 'Parse', 'name': 'Parse', 'type': 'xml', 'config': {
                'operation': 'parse', 'schemaId': source['id'], 'schemaText': source_contract, 'validateOutput': True,
                'inputMappings': {'xmlString': '${input.document}'},
            }},
            {'id': 'Compose', 'name': 'Compose', 'type': 'mapper', 'config': {
                'sourceSchemaId': source['id'], 'targetSchemaId': target['id'],
                'sourceSchemaText': source_contract, 'targetSchemaText': target_contract,
                'mappings': [{'source': '${last.order.name}', 'target': 'name'}],
            }},
            {'id': 'End', 'name': 'End', 'type': 'end'},
        ]
        self.assert_schema_flow([source, target], nodes, {'document': xml}, {'document': '<order/>'},
                                lambda output: self.assertEqual(output, {'name': 'Café'}))

    def assert_schema_flow(self, assets, nodes, payload, invalid, check_output):
        project = Project.model_validate({'id': 'sample-project', 'name': 'Sample Project', 'schemas': assets, 'tasks': [
            {'id': 'schema-flow', 'name': 'Schema Flow', 'kind': 'subtask', 'activities': nodes,
             'transitions': [{'id': str(i), 'source': source['id'], 'target': target['id']}
                             for i, (source, target) in enumerate(zip(nodes, nodes[1:]))]},
        ]})
        async def exercise():
            runtime = WorkflowRuntime()
            run = await runtime.run(project.tasks[0], payload, project=project)
            self.assertEqual(run.status, 'completed', run.logs)
            check_output(run.output)
            debugger = DebugManager(runtime)
            session = debugger.start(project, 'schema-flow', payload, {}, {}, [], pause_on_error=False)['sessionId']
            debug = await debugger.action(session, 'continue')
            self.assertEqual((debug['status'], debug['output']), ('completed', run.output), debug['logs'])
            rejected = await runtime.run(project.tasks[0], invalid, project=project)
            self.assertEqual(rejected.status, 'failed')
            return run.output

        expected = asyncio.run(exercise())
        for compiler in (engine_python_files, raw_python_files):
            with self.subTest(archive=compiler.__name__), TemporaryDirectory() as folder:
                for name, data in compiler(project.model_dump(), {'local': []}).items():
                    path = Path(folder, name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                result = subprocess.run([sys.executable, '-m', 'application.main', '--task', 'schema-flow', '--input', json.dumps(payload)],
                                        cwd=folder, capture_output=True, text=True, encoding='utf-8', timeout=75)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)
