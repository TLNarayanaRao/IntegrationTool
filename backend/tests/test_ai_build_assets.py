import base64
import asyncio
from decimal import Decimal
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from lxml import etree
from openpyxl import Workbook

from app.ai_build_assets import _calculation, prepare_assets, references
from app.main import app
from app.models import AIBuildAsset, SchemaAsset


def schema(root, field):
    return f'''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
      <xs:element name="{root}"><xs:complexType><xs:sequence>
        <xs:element name="{field}" type="xs:string"/>
      </xs:sequence></xs:complexType></xs:element>
    </xs:schema>'''.encode()


def workbook(source='Order.item', target='Delivery.product', transform=None):
    book = Workbook()
    book.active.append(['Source Field', 'Target Field', 'Transformation'])
    book.active.append([source, target, transform])
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def mapping_workbook(*rows):
    book = Workbook()
    book.active.append(['Source', 'Target', 'Transformation Rule'])
    for row in rows:
        book.active.append(row)
    data = BytesIO()
    book.save(data)
    book.close()
    return asset('mapping.xlsx', data.getvalue())


def asset(name, data):
    return AIBuildAsset(name=name, content=base64.b64encode(data).decode())


REQUIREMENT = ('Host POST /orders with a REST receiver. Source schema "order.xsd", target schema "delivery.xsd". '
               'Use workbook "mapping.xlsx" and return the mapped XML.')


class AIBuildAssetsTests(unittest.TestCase):
    def test_nested_workbook_expressions_and_conditional_publication(self):
        source = {'amount': 1250, 'name': ' Ada ', 'lines': [{'qty': 3, 'price': 1.5}, {'qty': 2, 'price': 4.0}]}
        expected = {'tier': 'PRIORITY', 'label': 'Order ADA', 'items': [{'total': 4.5}, {'total': 8.0}]}
        fields = [('amount', 'tier', 'IF(${amount} >= 1000, "PRIORITY", "STANDARD")'),
                  ('name', 'label', 'CONCAT("Order ", UPPER(TRIM(${name})))'),
                  ('lines.qty', 'items.total', 'ROUND(${lines.qty} * ${lines.price}, 2)')]
        schemas = [asset('source.json', json.dumps(source).encode()), asset('target.json', json.dumps(expected).encode())]
        requirement = ('Host POST /orders using a REST receiver. Parse JSON. '
                       'Use source schema "source.json", target schema "target.json" and workbook "mapping.xlsx".\n'
                       'If amount is at least 1000, send to Kafka topic orders.high, otherwise send to Kafka topic orders.low.')
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            def generate(rows):
                return client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement,
                    'design_assets': [item.model_dump() for item in [*schemas, mapping_workbook(*rows)]]})

            generated = generate(fields)
            self.assertEqual(generated.status_code, 200, generated.text)
            result = generated.json()
            self.assertEqual(json.loads(result['automaticSampleResult']['output']), expected)
            self.assertEqual(result['mappingReview'][2]['target'], 'items.total')
            publication = next(task for task in result['project']['tasks'] if task['name'] == 'Publication')
            self.assertEqual([item['config']['topic'] for item in publication['activities'] if item['type'] == 'kafka'],
                             ['orders.high', 'orders.low'])
            cases = result['project']['test_suites']['AI Router checks']['cases']
            self.assertEqual([[row['times'] for row in case['verify'] if row['task'] == publication['id']]
                              for case in cases], [[1, 0], [0, 1]])
            for invalid in ('EXEC(${name})', 'IF(${name}, "x", "y")', 'CONCAT(${name}, ${lines.price})'):
                rejected = generate([('name', 'label', invalid)])
                self.assertEqual(rejected.status_code, 422, rejected.text)
                self.assertIn('row 2', rejected.json()['detail'])

    def test_workbook_infers_copy_and_for_each_using_nested_collection_paths(self):
        text = {'type': 'string'}
        array = lambda items: {'type': 'array', 'items': items}
        record = lambda **properties: {'type': 'object', 'properties': properties}
        source = record(rows=array(record(code=text, tags=array(text))), audit=array(record(note=text)))
        target = record(orders=array(record(id=text, labels=array(text))), history=array(record(note=text)))
        assets = [asset('source.schema.json', json.dumps(source).encode()),
                  asset('target.schema.json', json.dumps(target).encode())]
        book = mapping_workbook(('$.rows[*]', 'orders[]', 'For each record'), ('rows.code', 'orders.id', 'Trim'),
                                ('rows.tags', 'orders.labels', 'For Each; uppercase'), ('audit', 'history', 'Copy'))
        req = 'Host POST /orders with a REST receiver and return the transformed document.'
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            def generate(workbook):
                return client.post('/api/ai/generate', json={'scope': 'project', 'requirement': req,
                    'design_assets': [item.model_dump() for item in [*assets, workbook]]})

            reply = generate(book)
            self.assertEqual(reply.status_code, 200, reply.text)
            project = reply.json()['project']
            compose = next(activity['config'] for task in project['tasks'] for activity in task['activities']
                           if activity['type'] == 'mapper')
            rules = {rule['target']: rule for rule in compose['mappings']}
            self.assertEqual(rules['orders']['operator'], 'for-each')
            self.assertEqual(rules['orders.labels']['operator'], 'for-each')
            self.assertEqual(rules['history']['operator'], 'copy-of')
            self.assertNotIn('history.note', rules)
            payload = {'rows': [{'code': ' X ', 'tags': ['a', 'b']}, {'code': 'Y', 'tags': []}],
                       'audit': [{'note': 'same'}]}
            preview = client.post('/api/mapper/test', json={
                'inputJson': json.dumps(payload), 'mappings': compose['mappings'], 'options': compose})
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertTrue(preview.json()['valid'], preview.text)
            self.assertEqual(preview.json()['output'],
                {'orders': [{'id': 'X', 'labels': ['A', 'B']}, {'id': 'Y', 'labels': []}], 'history': [{'note': 'same'}]})

            implicit = generate(mapping_workbook(('audit', 'history', 'For Each')))
            self.assertEqual(implicit.status_code, 200, implicit.text)
            implicit_rules = next(activity['config']['mappings'] for task in implicit.json()['project']['tasks']
                                  for activity in task['activities'] if activity['type'] == 'mapper')
            self.assertEqual([row['target'] for row in implicit_rules], ['history', 'history.note'])

            conflict = generate(mapping_workbook(('audit', 'history', 'Map-Copy'), ('audit.note', 'history.note', 'Trim')))
            self.assertEqual(conflict.status_code, 422, conflict.text)
            self.assertIn('mapping.xlsx, row 2', conflict.json()['detail'])
            self.assertIn('row 3', conflict.json()['detail'])
            incompatible = generate(mapping_workbook(('rows', 'orders', 'Copy-Of')))
            self.assertEqual(incompatible.status_code, 422, incompatible.text)
            self.assertIn('requires compatible item fields', incompatible.json()['detail'])

    def test_workbook_repeating_xsd_preserves_interleaved_choice_order_in_generated_flow(self):
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests

        def choice_schema(root, word, count):
            return f"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
              <xs:element name="{root}"><xs:complexType><xs:sequence>
                <xs:element name="row" maxOccurs="unbounded"><xs:complexType><xs:choice maxOccurs="unbounded">
                  <xs:element name="{word}" type="xs:string"/><xs:element name="{count}" type="xs:int"/>
                </xs:choice></xs:complexType></xs:element>
              </xs:sequence></xs:complexType></xs:element></xs:schema>""".encode()

        book = mapping_workbook(('Orders.row', 'Delivery.row', 'For Each'),
                                ('Orders.row.note', 'Delivery.row.message', 'Trim'),
                                ('Orders.row.count', 'Delivery.row.units', 'Copy-Of'))
        files = [asset('source.xsd', choice_schema('Orders', 'note', 'count')),
                 asset('target.xsd', choice_schema('Delivery', 'message', 'units')), book]
        xml = '<Orders><row><note> first </note><count>2</count><note> last </note></row><row><count>3</count><note> next </note></row></Orders>'
        result_xml = '<Delivery><row><message>first</message><units>2</units><message>last</message></row><row><units>3</units><message>next</message></row></Delivery>'
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            generated = client.post('/api/ai/generate', json={'scope': 'project',
                'requirement': 'Host POST /orders with a REST receiver and return the mapped XML.',
                'design_assets': [item.model_dump() for item in files]})
            self.assertEqual(generated.status_code, 200, generated.text)
            data = generated.json()
            compose = next(activity['config'] for task in data['project']['tasks'] for activity in task['activities']
                           if activity['type'] == 'mapper')
            rules = {r['target']: r for r in compose['mappings']}
            self.assertEqual(rules['Delivery.row.#xmlOrder']['xmlOrderAliases'], {'note': 'message', 'count': 'units'})
            self.assertTrue(any('original order' in message for message in data['planningDecisions']))
            preview = client.post('/api/mapper/test', json={'input': xml,
                'mappings': compose['mappings'], 'options': compose})
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertTrue(preview.json()['valid'], preview.text)
            self.assertEqual(preview.json()['outputText'], result_xml)

        project = {'id': 'ai-repeating-choice', **data['project']}
        project['tasks'][0]['id'] = 'main'
        payload = {'body': xml}
        expected = {'__httpResponse': True, 'statusCode': 200, 'headers': {'content-type': 'application/xml'}, 'body': result_xml}
        parity = PythonMapperParityTests()
        parity.assert_studio(project, payload, expected)
        from app.raw_python import engine_python_files, raw_python_files

        for compiler in (engine_python_files, raw_python_files):
            with self.subTest(archive=compiler.__name__):
                result = parity.exported_result(compiler, project, payload, test_zip=True)
                self.assertEqual((result['statusCode'], result['headers'], result['body']),
                                 (200, {'content-type': 'application/xml'}, result_xml))

    def test_generated_mapping_preserves_required_nillable_xsd_fields(self):
        source = schema('Article', 'label').replace(b'type="xs:string"', b'type="xs:string" nillable="true"')
        target = schema('Product', 'name').replace(b'type="xs:string"', b'type="xs:string" nillable="true"')
        files = [asset('source.xsd', source), asset('target.xsd', target)]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            generated = client.post('/api/ai/generate', json={'scope': 'project',
                'requirement': 'Transform the source document.\nMap field Article.label to Product.name.',
                'design_assets': [item.model_dump() for item in files]})
            self.assertEqual(generated.status_code, 200, generated.text)
            config = next(item['config'] for task in generated.json()['project']['tasks'] for item in task['activities']
                          if item['type'] == 'mapper')
            response = client.post('/api/mapper/test', json={'inputJson': '{"label": null}',
                'mappings': config['mappings'], 'options': config})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['valid'], response.text)
            output = etree.fromstring(response.json()['outputText'].encode())
            self.assertEqual(output.find('name').get('{http://www.w3.org/2001/XMLSchema-instance}nil'), 'true')

    def test_generated_preview_handles_scalar_documents_and_wide_deep_documents(self):
        wide = {f'field{index}': index for index in range(160)}
        contract = {'type': 'object', 'properties': {name: {'type': 'integer'} for name in wide},
                    'required': list(wide)}
        for level in range(14):
            name = f'level{level}'
            wide = {name: wide}
            contract = {'type': 'object', 'properties': {name: contract}, 'required': [name]}
        cases = [
            ('Transform the source data.', contract, wide, wide, 160),
            ('Transform the source data.\nMap field value to value.', {'type': 'integer'},
             37, {'value': 37}, 1),
        ]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            for prompt, schema, value, expected, count in cases:
                files = [asset(name, json.dumps(schema).encode()) for name in ('source.schema.json', 'target.schema.json')]
                generated = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': prompt,
                    'design_assets': [item.model_dump() for item in files]})
                self.assertEqual(generated.status_code, 200, generated.text)
                config = next(item['config'] for task in generated.json()['project']['tasks'] for item in task['activities']
                              if item['type'] == 'mapper')
                preview = client.post('/api/mapper/test', json={'inputJson': json.dumps(value),
                    'mappings': config['mappings'], 'options': config})
                self.assertEqual(preview.status_code, 200, preview.text)
                self.assertTrue(preview.json()['valid'], preview.text)
                self.assertEqual(preview.json()['output'], expected)
                self.assertEqual(preview.json()['mappingCount'], count)

    def test_nested_xsd_previews_preserve_repeats_attributes_and_simple_content(self):
        source = b'''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="Batch"><xs:complexType><xs:sequence>
            <xs:element name="section" maxOccurs="unbounded"><xs:complexType><xs:sequence>
              <xs:element name="line" maxOccurs="unbounded"><xs:complexType><xs:simpleContent>
                <xs:extension base="xs:string"><xs:attribute name="code" type="xs:string" use="required"/></xs:extension>
              </xs:simpleContent></xs:complexType></xs:element>
            </xs:sequence></xs:complexType></xs:element>
          </xs:sequence></xs:complexType></xs:element>
          <xs:element name="Other" type="xs:string"/>
        </xs:schema>'''
        target = {'type': 'object', 'properties': {'groups': {'type': 'array', 'items': {
            'type': 'object', 'properties': {'items': {'type': 'array', 'items': {
                'type': 'object', 'properties': {'id': {'type': 'string'}, 'label': {'type': 'string'}}}}}}}}}
        request = ('Transform the source document.\nMap field Batch.section.line.@code to groups.items.id.\n'
                   'Map field Batch.section.line.#text to groups.items.label using uppercase.')
        payload = {'section': [{'line': [{'@code': 'a', '#text': 'one'}, {'@code': 'b', '#text': 'two'}]},
                               {'line': [{'@code': 'c', '#text': 'three'}]}]}
        expected = {'groups': [{'items': [{'id': 'a', 'label': 'ONE'}, {'id': 'b', 'label': 'TWO'}]},
                               {'items': [{'id': 'c', 'label': 'THREE'}]}]}
        files = [asset('source.xsd', source), asset('target.schema.json', json.dumps(target).encode())]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            for parse in ('', 'Parse JSON.\n'):
                generated = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': parse + request,
                    'design_assets': [item.model_dump() for item in files],
                    'design_file_roles': {'source_schema': 'source.xsd', 'source_root': 'Batch',
                                          'target_schema': 'target.schema.json'}})
                self.assertEqual(generated.status_code, 200, generated.text)
                config = next(item['config'] for task in generated.json()['project']['tasks'] for item in task['activities']
                              if item['type'] == 'mapper')
                samples = [{'inputJson': json.dumps(payload)}]
                if not parse:
                    samples.extend([{'inputJson': json.dumps({'Batch': payload})},
                                    {'input': '<Batch><section><line code="a">one</line><line code="b">two</line></section>'
                                              '<section><line code="c">three</line></section></Batch>'}])
                for sample in samples:
                    reply = client.post('/api/mapper/test', json={**sample, 'mappings': config['mappings'], 'options': config})
                    self.assertEqual(reply.status_code, 200, reply.text)
                    self.assertTrue(reply.json()['valid'], reply.text)
                    self.assertEqual(reply.json()['output'], expected)
                if parse:
                    from backend.tests.test_python_mapper_parity import PythonMapperParityTests
                    from app.data_formats import DataFormats

                    project = {'id': 'nested-xsd-mapping-parity', **generated.json()['project'], 'active_task_id': 'main'}
                    project['tasks'][0]['id'] = 'main'
                    parity = PythonMapperParityTests()
                    parity.assert_studio(project, json.dumps(payload), expected)
                    parity.assert_exports(project, json.dumps(payload), expected, test_zip=True)
                    xsd_number = schema('Measure', 'count').decode().replace('xs:string', 'xs:integer')
                    parsed = DataFormats().json_activity({'schemaText': xsd_number, 'schemaType': 'XSD',
                        'xsdTreeOutput': True, 'jsonString': {'count': 4}}, {'last': {}})
                    self.assertIs(type(parsed['Measure']['count']), int)

    def test_generated_json_contracts_keep_nested_refs_and_validate_source_before_mapping(self):
        from app.schema_validation import schema_errors

        shape = {'$ref': '#/$defs/Batch', '$defs': {
            'Batch': {'type': 'array', 'items': {'$ref': '#/$defs/Row'}},
            'Row': {'allOf': [{'type': 'object', 'properties': {'id': {'type': 'integer'}}, 'required': ['id']},
                              {'type': 'object', 'properties': {'labels': {'type': 'array', 'items': {'type': 'string'}}},
                               'required': ['labels']}]}}}
        files = [asset(name, json.dumps(shape).encode()) for name in ('source.schema.json', 'target.schema.json')]
        request = ('Transform the source data.\nMap field value.id to value.id.\n'
                   'Map field value.labels to value.labels.')
        value = [{'id': 1, 'labels': ['alpha', 'beta']}, {'id': 2, 'labels': ['gamma']}]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            generated = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': request,
                'design_assets': [item.model_dump() for item in files]})
            self.assertEqual(generated.status_code, 200, generated.text)
            tasks = {task['name']: task for task in generated.json()['project']['tasks']}
            self.assertEqual(schema_errors({'request': value, 'value': {'document': value}}, tasks['Publication']['input_schema']), [])
            config = next(item['config'] for item in tasks['Transformation']['activities'] if item['type'] == 'mapper')
            options = {'mappings': config['mappings'], 'options': config}
            preview = client.post('/api/mapper/test', json={**options, 'inputJson': json.dumps(value)})
            invalid = client.post('/api/mapper/test', json={**options, 'inputJson': '[{"id":"wrong","labels":[]}]'})
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertTrue(preview.json()['valid'], preview.text)
            self.assertEqual(preview.json()['output'], {'value': value})
            self.assertEqual(invalid.status_code, 400, invalid.text)
            self.assertIn('source JSON Schema', invalid.json()['detail'])
            self.assertIn('0.id', invalid.json()['detail'])
            from app.raw_python import engine_python_files, raw_python_files
            from backend.tests.test_python_mapper_parity import PythonMapperParityTests

            project = {'id': 'composed-json-mapping-parity', **generated.json()['project'], 'active_task_id': 'main'}
            project['tasks'][0]['id'] = 'main'
            parity = PythonMapperParityTests()
            expected = {'result': value}
            parity.assert_studio(project, json.dumps(value), expected, debug_output=value)
            # The runtime archive emits the task return envelope, and the generated
            # Python archive emits the document. The mapped array must match in both.
            self.assertEqual(parity.exported_result(raw_python_files, project, json.dumps(value), test_zip=True), value)
            self.assertEqual(parity.exported_result(engine_python_files, project, json.dumps(value), test_zip=True), expected)

    def test_map_and_test_normalizes_json_samples_for_an_xsd_generated_flow(self):
        files = [asset('order.xsd', schema('Order', 'item')),
                 asset('delivery.xsd', schema('Delivery', 'product')),
                 asset('mapping.xlsx', workbook(transform='Uppercase'))]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            generated = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': REQUIREMENT,
                'design_assets': [item.model_dump() for item in files]})
            self.assertEqual(generated.status_code, 200, generated.text)
            project = generated.json()['project']
            self.assertTrue(any(item['type'] == 'xml' and item['config'].get('operation') == 'parse'
                                for item in project['tasks'][0]['activities']))
            config = next(item['config'] for task in project['tasks'] for item in task['activities']
                          if item['type'] == 'mapper')
            options = {'mappings': config['mappings'], 'options': config}
            for sample in ({'inputJson': '{"item":"blue"}'}, {'inputJson': '{"Order":{"item":"blue"}}'},
                           {'input': '<Order><item>blue</item></Order>'}):
                with self.subTest(sample=sample):
                    reply = client.post('/api/mapper/test', json={**options, **sample})
                    self.assertEqual(reply.status_code, 200, reply.text)
                    result = reply.json()
                    self.assertTrue(result['valid'])
                    self.assertEqual(etree.fromstring(result['outputText'].encode()).findtext('product'), 'BLUE')
            invalid = client.post('/api/mapper/test', json={**options, 'inputJson': '{}'})
            self.assertEqual(invalid.status_code, 400)
            self.assertIn('Test input does not match the source XSD', invalid.json()['detail'])
            self.assertNotIn('mappingErrors', invalid.json())

    def test_map_and_test_accepts_raw_request_or_complete_stage_envelope(self):
        request = {'order': {'id': 'A1'}}
        envelope = {'request': request, 'value': request, 'original': {'body': request}, 'transactionId': 'test'}
        rules = [{'target': 'id', 'source': '${input.request.order.id}'},
                 {'target': 'upstream', 'source': '${last.order.id}'}]
        with TestClient(app) as client:
            for value in (request, envelope):
                result = client.post('/api/mapper/test', json={
                    'input': value, 'mappings': rules, 'options': {'sampleSource': {'stageInput': True}},
                })
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()['output'], {'id': 'A1', 'upstream': 'A1'})

    def test_mapping_workbook_only_requires_three_standard_columns(self):
        def mapping(headers, rows):
            book = Workbook()
            book.active.title = 'Field Mapping'
            book.active.append(['Mapping project description'])
            book.active.append([])
            book.active.append(headers)
            for row in rows:
                book.active.append(row)
            output = BytesIO()
            book.save(output)
            book.close()
            return asset('mapping.xlsx', output.getvalue())

        source = {'type': 'object', 'properties': {'status': {'type': 'string'}, 'discount': {'type': 'number'}}}
        target = {'type': 'object', 'properties': {'code': {'type': 'string'}, 'reduction': {'type': 'number'}}}
        schemas = [asset('source.schema.json', json.dumps(source).encode()),
                   asset('target.schema.json', json.dumps(target).encode())]
        rows = [['status', 'code', 'Trim, uppercase, then map PAID→CONFIRMED; PENDING→OPEN.'],
                ['discount', 'reduction', 'Convert to decimal, round to two places, and store as a positive reduction amount.']]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            def generate(book):
                return client.post('/api/ai/generate', json={
                    'scope': 'project', 'requirement': 'Host POST /orders using a REST receiver. Return the mapped document.',
                    'design_assets': [item.model_dump() for item in [*schemas, book]],
                    'samples': [{'name': 'mapped.json', 'content': '{"status":" paid ", "discount":-3.245}',
                                 'expected': {'format': 'json', 'content': '{"code":"CONFIRMED", "reduction":3.24}'}},
                                {'name': 'unknown.json', 'content': '{"status":"unknown","discount":4}'}],
                })
            valid = generate(mapping(['Source', 'Target', 'Transformation Rule'], rows))
            self.assertEqual(valid.status_code, 200, valid.text)
            normal, unknown = valid.json()['sampleResults']
            self.assertTrue(normal.get('expectedMatched'), normal)
            self.assertIn('required lookup table', unknown['message'])
            missing_rule = generate(mapping(['Source', 'Target', 'Sample output'], [['status', 'code', 'CONFIRMED']]))
            self.assertEqual(missing_rule.status_code, 422)
            self.assertIn('row 3 needs a Transformation Rule column', missing_rule.json()['detail'])
            blank_rule = generate(mapping(['Source', 'Target', 'Transformation Rule'], [['status', 'code', None]]))
            self.assertEqual(blank_rule.status_code, 422)
            self.assertIn('row 4 needs a Transformation Rule', blank_rule.json()['detail'])

    def test_plain_json_and_xml_samples_can_define_either_side(self):
        formats = {
            'json': ('{"order":{"id":"A1"}}', '{"delivery":{"code":"example"}}', '{"delivery":{"code":"A1"}}'),
            'xml': ('<order xmlns="urn:orders"><id>A1</id></order>',
                    '<delivery xmlns="urn:delivery"><code>example</code></delivery>',
                    '<delivery xmlns="urn:delivery"><code>A1</code></delivery>'),
        }
        mapping = asset('mapping.xlsx', workbook('order.id', 'delivery.code')).model_dump()
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            for source_format, (source, _, _) in formats.items():
                for target_format, (_, template, expected) in formats.items():
                    with self.subTest(source=source_format, target=target_format):
                        source_name, target_name = f'incoming.{source_format}', f'delivery.{target_format}'
                        uploads = [asset(target_name, template.encode()).model_dump(),
                                   asset(source_name, source.encode()).model_dump(), mapping]
                        checked = client.post('/api/ai/design-assets/inspect', json={'design_assets': uploads})
                        self.assertEqual(checked.status_code, 200, checked.text)
                        for name, format_ in ((source_name, source_format), (target_name, target_format)):
                            info = checked.json()[name]
                            self.assertTrue(info['sample'], info)
                            self.assertEqual(info['format'], format_)
                        request = {'scope': 'project',
                                   'requirement': 'Host POST /orders with a REST receiver and return the mapped document.',
                                   'design_assets': uploads,
                                   'design_file_roles': {'source_schema': source_name, 'target_schema': target_name,
                                                         'mapping_workbooks': ['mapping.xlsx']},
                                   'samples': [{'name': source_name, 'content': source,
                                                'expected': {'format': target_format, 'content': expected}}]}
                        result = client.post('/api/ai/generate', json=request)
                        self.assertEqual(result.status_code, 200, result.text)
                        proposal = result.json()
                        self.assertTrue(proposal['sampleResults'][0].get('expectedMatched'), proposal['sampleResults'])
                        self.assertTrue(any(f'Infer the target contract from {target_name}' in decision
                                            for decision in proposal['planningDecisions']))

    def test_json_sample_preserves_body_field_after_listener_parses_document(self):
        from tests.test_python_mapper_parity import PythonMapperParityTests

        source = {'body': {'id': 'A1'}}
        target = {'delivery': {'code': 'A1'}}
        uploads = [asset('source.json', json.dumps(source).encode()), asset('target.json', json.dumps(target).encode()),
                   asset('mapping.xlsx', workbook('body.id', 'delivery.code'))]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            generated = client.post('/api/ai/generate', json={
                'scope': 'project', 'requirement': 'Host POST /convert with a REST receiver and return the mapped document.',
                'design_assets': [upload.model_dump() for upload in uploads],
            })
        self.assertEqual(generated.status_code, 200, generated.text)
        exported = {'id': 'ai-body-field', **generated.json()['project'], 'active_task_id': 'main'}
        exported['tasks'][0]['id'] = 'main'
        PythonMapperParityTests().assert_studio(exported, {'body': source}, {
            '__httpResponse': True, 'statusCode': 200, 'headers': {'content-type': 'application/json'}, 'body': target,
        })

    def test_root_array_samples_keep_array_body_in_run_debug_and_archives(self):
        from app.raw_python import engine_python_files, raw_python_files
        from tests.test_python_mapper_parity import PythonMapperParityTests

        source = [{'code': 'A'}, {'code': 'B'}]
        target = [{'id': 'A'}, {'id': 'B'}]
        uploads = [asset('source.json', json.dumps(source).encode()), asset('target.json', json.dumps(target).encode()),
                   asset('mapping.xlsx', workbook('code', 'id'))]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            generated = client.post('/api/ai/generate', json={
                'scope': 'project', 'requirement': 'Host POST /convert with a REST receiver and return the transformed document.',
                'design_assets': [upload.model_dump() for upload in uploads],
                'samples': [{'name': 'array.json', 'content': json.dumps(source),
                             'expected': {'format': 'json', 'content': json.dumps(target)}},
                            {'name': 'empty-array.json', 'content': '[]',
                             'expected': {'format': 'json', 'content': '[]'}}],
            })
        self.assertEqual(generated.status_code, 200, generated.text)
        proposal = generated.json()
        self.assertTrue(all(result.get('expectedMatched') for result in proposal['sampleResults']), proposal['sampleResults'])
        compose = next(activity for task in proposal['project']['tasks'] for activity in task['activities']
                       if activity['type'] == 'mapper')
        preview = TestClient(app).post('/api/mapper/test', json={'input': source, 'mappings': compose['config']['mappings'],
                                                               'options': compose['config']})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['output']['value'], target)
        exported = {'id': 'ai-root-array', **proposal['project'], 'active_task_id': 'main'}
        exported['tasks'][0]['id'] = 'main'
        expected = {'__httpResponse': True, 'statusCode': 200, 'headers': {'content-type': 'application/json'}, 'body': target}
        sample = {'body': source}
        parity = PythonMapperParityTests()
        parity.assert_studio(exported, sample, expected)
        for compiler in (raw_python_files, engine_python_files):
            result = parity.exported_result(compiler, exported, sample, test_zip=True)
            self.assertEqual({key: result[key] for key in ('statusCode', 'headers', 'body')},
                             {key: expected[key] for key in ('statusCode', 'headers', 'body')})

    def test_ai_inspects_xsd_roots_and_applies_independent_workbook_sheets(self):
        def xsd(filename, root, fields):
            header = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
            elements = ''.join(f'<xs:element name="{field}" type="xs:string"/>' for field in fields)
            template = ('<xs:element name="Other" type="xs:string"/>'
                        f'<xs:element name="{root}"><xs:complexType><xs:sequence>{elements}'
                        '</xs:sequence></xs:complexType></xs:element></xs:schema>')
            return asset(filename, (header + template).encode())

        def sheets(filename, title, source, target):
            book = Workbook()
            book.active.title = 'First (unused)'
            book.active.append(['Source Field', 'Target Field'])
            book.active.append(['Other', 'Other'])
            selected = book.create_sheet(title)
            selected.append(['Source Field', 'Target Field'])
            selected.append([source, target])
            book.create_sheet('Filters').append(['Condition'])
            output = BytesIO()
            book.save(output)
            book.close()
            return asset(filename, output.getvalue())

        design_assets = [item.model_dump() for item in (
            xsd('source.xsd', 'Order', ('left', 'right')), xsd('target.xsd', 'Delivery', ('one', 'two')),
            sheets('first.xlsx', 'Left field', 'Order.left', 'Delivery.one'),
            sheets('second.xlsx', 'Right field', 'Order.right', 'Delivery.two'),
        )]
        roles = {'source_schema': 'source.xsd', 'target_schema': 'target.xsd',
                 'source_root': '{}Order', 'target_root': '{}Delivery',
                 'mapping_workbooks': ['first.xlsx', 'second.xlsx'],
                 'mapping_worksheets': {'first.xlsx': 'Left field', 'second.xlsx': 'Right field'}}
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            inspected = client.post('/api/ai/design-assets/inspect', json={'design_assets': design_assets})
            self.assertEqual(inspected.status_code, 200, inspected.text)
            options = inspected.json()
            self.assertEqual([root['id'] for root in options['source.xsd']['roots']], ['{}Other', '{}Order'])
            self.assertEqual([root['id'] for root in options['target.xsd']['roots']], ['{}Other', '{}Delivery'])
            self.assertEqual(options['first.xlsx']['worksheets'], ['First (unused)', 'Left field'])
            self.assertEqual(options['second.xlsx']['worksheets'], ['First (unused)', 'Right field'])
            request = {'scope': 'project', 'design_assets': design_assets, 'design_file_roles': roles,
                       'requirement': ('Host POST /orders with a REST receiver. Return the mapped XML.\n'
                                       'Source root: "Other". Target root: "Other". Mapping sheet: "Obsolete".'),
                       'samples': [{'name': 'order.xml', 'content': '<Order><left>L</left><right>R</right></Order>',
                                    'expected': {'format': 'xml', 'content': '<Delivery><one>L</one><two>R</two></Delivery>'}}]}
            generated = client.post('/api/ai/generate', json=request)
            self.assertEqual(generated.status_code, 200, generated.text)
            self.assertTrue(generated.json()['sampleResults'][0]['expectedMatched'])
            invalid = client.post('/api/ai/generate', json={**request, 'design_file_roles': {
                **roles, 'mapping_worksheets': {**roles['mapping_worksheets'], 'first.xlsx': 'Filters'}}})
            self.assertEqual(invalid.status_code, 422)
            self.assertIn('worksheet Filters was not found', invalid.json()['detail'])

    def test_selected_upload_roles_override_prompt_and_upload_order(self):
        uploaded = [
            asset('first.xsd', schema('Delivery', 'product')),
            asset('unused.xlsx', workbook('Order.missing', 'Delivery.product')),
            asset('second.xsd', schema('Order', 'item')),
            asset('selected.xlsx', workbook(transform='uppercase')),
        ]
        request = {
            'scope': 'project',
            'requirement': ('Host POST /orders with a REST receiver. Source schema "missing.xsd". '
                            'Target schema "first.xsd". Use workbook "old.xlsx". Return the mapped XML.'),
            'design_assets': [item.model_dump() for item in uploaded],
            'design_file_roles': {
                'source_schema': 'second.xsd', 'target_schema': 'first.xsd',
                'mapping_workbooks': ['selected.xlsx'],
            },
            'samples': [{
                'name': 'order.xml', 'content': '<Order><item>blue</item></Order>',
                'expected': {'format': 'xml', 'content': '<Delivery><product>BLUE</product></Delivery>'},
            }],
        }
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json=request)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['sampleResults'][0]['expectedMatched'])
            roles = request['design_file_roles']
            partial = client.post('/api/ai/generate', json={**request, 'design_file_roles': {**roles, 'target_schema': None}})
            self.assertEqual(partial.status_code, 422)
            self.assertIn('Select both', partial.json()['detail'])
            wrong_type = client.post('/api/ai/generate', json={**request, 'design_file_roles': {**roles, 'mapping_workbooks': ['first.xsd']}})
            self.assertEqual(wrong_type.status_code, 422)
            self.assertIn('Select an uploaded XLSX workbook', wrong_type.json()['detail'])

    def test_expected_output_comparison_is_structural_and_strict(self):
        from app.ai_output_check import first_output_difference

        compare = first_output_difference
        self.assertIsNone(compare('{"n":1.0,"flag":true}', '{"flag":true,"n":1}', 'json', {}))
        self.assertIn('/items/0', compare('{"items":[true]}', '{"items":[1]}', 'json', {}))
        self.assertIn('/missing~1key', compare('{"missing/key":1}', '{}', 'json', {}))
        with self.assertRaisesRegex(ValueError, 'Duplicate JSON key'):
            compare('{"x":1,"x":2}', '{"x":2}', 'json', {})
        self.assertIsNone(compare('<p:root xmlns:p="urn:order" a="1" b="2">\n  <p:item>ok</p:item>\n</p:root>',
                                  '<root xmlns="urn:order" b="2" a="1"><item>ok</item></root>', 'xml', {}))
        self.assertIn('/root/item[1]', compare('<root><item>a</item></root>', '<root><item>b</item></root>', 'xml', {}))
        self.assertIn('Element name', compare('<root><a/><b/></root>', '<root><b/><a/></root>', 'xml', {}))
        self.assertIn('Text differs', compare('<root xml:space="preserve"> <item/></root>',
                                              '<root xml:space="preserve"><item/></root>', 'xml', {}))
        with self.assertRaisesRegex(ValueError, 'DTDs are disabled'):
            compare('<!DOCTYPE root><root/>', '<root/>', 'xml', {})

    def test_merges_workbooks_eliminates_duplicate_parser_and_checks_each_sample(self):
        from app.debugger import DebugManager
        from app.models import Project
        from app.raw_python import engine_python_files, raw_python_files
        from app.runtime import WorkflowRuntime
        from tests.test_python_mapper_parity import PythonMapperParityTests

        document = {'type': 'object', 'properties': {'id': {'type': 'string'}, 'total': {'type': 'integer'}},
                    'required': ['id', 'total']}
        requirement = ('Use an EMS receiver, parse JSON, transform, then publish to Pub/Sub. '
                       'Source schema "source.schema.json"; target schema "target.schema.json". '
                       'Use workbook "identifiers.xlsx".\nDelivery policy: confirmed')
        designs = [asset('source.schema.json', json.dumps(document).encode()),
                   asset('target.schema.json', json.dumps(document).encode()),
                   asset('identifiers.xlsx', workbook('id', 'id', 'Uppercase')),
                   asset('totals.xlsx', workbook('total', 'total'))]
        request = {'scope': 'project', 'requirement': requirement,
                   'design_assets': [item.model_dump() for item in designs],
                   'samples': [
                       {'name': 'valid.json', 'content': '{"id":"abc","total":42}',
                        'expected': {'format': 'json', 'content': '{"total":42.0,"id":"ABC"}'}},
                       {'name': 'invalid.json', 'content': '{"id":"abc"}'},
                       {'name': 'wrong-total.json', 'content': '{"id":"abc","total":42}',
                        'expected': {'format': 'json', 'content': '{"id":"ABC","total":43}'}},
                   ]}
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            client = TestClient(app)
            result = client.post('/api/ai/generate', json=request)
            self.assertEqual(result.status_code, 200, result.text)
            draft = result.json()
            router, main = draft['project']['tasks'][:2]
            child = next(item for item in draft['project']['tasks'] if item['name'] == 'Transformation')
            self.assertEqual([item['type'] for item in router['activities']], ['ems', 'json', 'call_task', 'confirm', 'end'])
            self.assertEqual([item['type'] for item in main['activities']], ['start', *['call_task'] * 5, 'end'])
            self.assertEqual(main['activities'][4]['config']['inputMappings'], {'payload': '${input}'})
            self.assertEqual([item['type'] for item in child['activities']], ['start', 'mapper', 'end'])
            parsers = [(task['name'], activity) for task in draft['project']['tasks'] for activity in task['activities']
                       if activity['config'].get('operation') == 'parse']
            self.assertEqual([task for task, _ in parsers], ['Router'])
            self.assertTrue(parsers[0][1]['config']['validateOutput'])
            decisions = ' '.join(draft['planningDecisions'])
            self.assertIn('identifiers.xlsx, totals.xlsx', decisions)
            self.assertIn('input is parsed once', decisions)
            self.assertEqual([(case['name'], case['status']) for case in draft['sampleResults']],
                             [('valid.json', 'passed'), ('invalid.json', 'failed'), ('wrong-total.json', 'failed')])
            self.assertEqual(json.loads(draft['sampleResults'][0]['output']), {'id': 'ABC', 'total': 42})
            self.assertTrue(draft['sampleResults'][0]['expectedMatched'])
            self.assertIn('/total', draft['sampleResults'][2]['message'])
            self.assertEqual(json.loads(draft['sampleResults'][2]['actual']['output']), {'id': 'ABC', 'total': 42})
            request['design_assets'][-1] = asset('totals.xlsx', workbook('id', 'id')).model_dump()
            duplicate = client.post('/api/ai/generate', json=request)
            self.assertEqual(duplicate.status_code, 422)
            self.assertIn('totals.xlsx: Workbook row 2 maps target id more than once', duplicate.json()['detail'])
            self.assertIn('identifiers.xlsx, row 2', duplicate.json()['detail'])

        project = Project.model_validate({'id': 'optimized-mapping', **draft['project']})
        for resource in project.resources:
            resource.config['mode'] = 'memory'
        resources = {resource.id: resource for resource in project.resources}
        event = {'body': request['samples'][0]['content']}
        expected = {'id': 'ABC', 'total': 42}

        async def run(debugging):
            runtime = WorkflowRuntime()
            starter = project.tasks[0]
            receiver = starter.activities[0]
            context = {'resources': resources, 'properties': {}, 'context': {}, 'last': {}}
            await runtime.messaging('ems', {
                'operation': 'queue_sender', 'resourceId': receiver.config['resourceId'], 'message': event['body'],
            }, context)
            if debugging:
                debugger = DebugManager(runtime)
                session = debugger.start(project, starter.id, {}, resources, {}, [])['sessionId']
                received = await runtime.messaging('ems', receiver.config, context)
                view = await debugger.trigger_event(session, received)
                self.assertEqual(view['status'], 'listening', view.get('logs'))
                self.assertTrue(view['output']['confirmed'])
            else:
                result = await runtime.run(starter, {}, resources=resources, project=project)
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertTrue(result.output['confirmed'])
                publication = result.activity_outputs['Publication']['input']
                router_input = result.activity_outputs['Call-Main']['input']
                self.assertEqual(publication['request'], json.loads(event['body']))
                self.assertEqual(publication['value']['document'], expected)
                self.assertEqual(publication['transactionId'], router_input['transactionId'])
            self.assertFalse(runtime.acknowledgements)
            self.assertEqual([message['data'] for queue in runtime.messages.values() for message in queue], [expected])

        for debugging in (False, True):
            asyncio.run(run(debugging))
        exported = project.model_dump()
        exported['tasks'] = [{**child, 'id': 'main'}]
        exported['active_task_id'] = 'main'
        for compiler in (engine_python_files, raw_python_files):
            with self.subTest(archive=compiler.__name__):
                result = PythonMapperParityTests().exported_result(compiler, exported, {'request': json.loads(event['body'])})
                self.assertEqual(result['value']['document'], expected)

    def test_optimizer_preserves_parsers_with_explicit_settings_and_rejects_generated_cycles(self):
        from app.ai_build_assets import attach_mapping
        from app.ai_builder import _review_proposal, local_proposal

        source = b'{"type":"object","properties":{"id":{"type":"string"}}}'
        requirement = ('Use an EMS receiver, parse JSON, transform, then publish to Pub/Sub. '
                       'Source schema "source.schema.json"; target schema "target.schema.json".')
        bundle = prepare_assets(requirement, [asset('source.schema.json', source), asset('target.schema.json', source)])
        proposal = local_proposal(requirement, 'project')
        main = proposal['project']['tasks'][0]
        parser = next(item for item in main['activities'] if item['type'] == 'json')
        parser['config']['duplicateKeyPolicy'] = 'Error'
        result = _review_proposal(attach_mapping(proposal, bundle))
        self.assertTrue(any(item['config'].get('duplicateKeyPolicy') == 'Error' for item in result['project']['tasks'][0]['activities']))

        cyclic = local_proposal('Parse JSON and log the parsed document.', 'project')
        task = cyclic['project']['tasks'][0]
        _, parser, log, _ = task['activities']
        task['transitions'].append({'id': 'back', 'source': log['id'], 'target': parser['id']})
        with self.assertRaisesRegex(ValueError, 'cyclic transitions'):
            _review_proposal(cyclic)

    def test_calculations_are_numeric_and_resolve_only_known_scalar_fields(self):
        fields = {'qty': {'type': 'integer', 'repeats': ()},
                  'rate': {'type': 'number', 'repeats': ()},
                  'code': {'type': 'string', 'repeats': ()},
                  'rows': {'type': 'integer', 'repeats': ('rows',)}}
        target = fields['rate']
        self.assertEqual(_calculation('${qty} * (${rate} - .5)', fields, target, 2, 'qty'),
                         'multiply(${last.qty}, subtract(${last.rate}, 0.5))')
        for value in ('${qty} * ${missing}', '${qty} + ${code}', '${qty} + ${rows}',
                      '${qty} ** 2', '${qty} + max(1, 2)', '_field0 + ${qty}', '${rate} / 2'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'Workbook row 2'):
                _calculation(value, fields, target, 2, 'qty')

    def test_order_sample_generates_and_publishes_30_verified_fields(self):
        from app.debugger import DebugManager
        from app.models import Project
        from app.raw_python import engine_python_files, raw_python_files
        from app.runtime import WorkflowRuntime
        from tests.test_python_mapper_parity import PythonMapperParityTests

        folder = Path(__file__).resolve().parents[2] / 'frontend/public/samples/ai-ems-pubsub'
        design = [asset(name, (folder / name).read_bytes()).model_dump()
                  for name in ('source-order.schema.json', 'order-settlement.xsd', 'order-mapping.xlsx')]
        payload = (folder / 'source-order.json').read_text(encoding='utf-8')
        self.assertEqual(len(json.loads(payload)), 20)
        request = {
            'scope': 'project', 'design_assets': design, 'sample_input': payload,
            'requirement': (folder / 'requirement.txt').read_text(encoding='utf-8'),
        }
        client = TestClient(app)
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), patch.object(
                WorkflowRuntime, 'messaging', side_effect=AssertionError('Sample preview must not call a broker')):
            result = client.post('/api/ai/generate', json=request)
            rejected_input = client.post('/api/ai/generate', json={**request, 'sample_input': '{}'})
            expected = (folder / 'expected-order.xml').read_text(encoding='utf-8')
            assertions = client.post('/api/ai/generate', json={
                'scope': 'project', 'design_assets': design, 'requirement': request['requirement'],
                'samples': [
                    {'name': 'order.json', 'content': payload, 'expected': {'format': 'xml', 'content': expected}},
                    {'name': 'wrong-invoice.json', 'content': payload,
                     'expected': {'format': 'xml', 'content': expected.replace('30857', '30858')}},
                ],
            })
        self.assertEqual(result.status_code, 200, result.text)
        draft = result.json()
        self.assertIn('30 workbook rows', draft['summary'])
        self.assertEqual(draft['assetFindings'], [])
        self.assertEqual(draft['sampleVerification']['status'], 'passed')
        self.assertEqual(draft['sampleVerification']['format'], 'XML')
        self.assertEqual(assertions.status_code, 200, assertions.text)
        matched, mismatch = assertions.json()['sampleResults']
        self.assertEqual(matched['status'], 'passed', matched)
        self.assertTrue(matched['expectedMatched'])
        self.assertEqual(mismatch['status'], 'failed')
        self.assertIn('/OrderSettlement/InvoiceTotalCents[1]', mismatch['message'])
        self.assertIn('<InvoiceTotalCents>30857</InvoiceTotalCents>', mismatch['actual']['output'])
        self.assertEqual(rejected_input.status_code, 200, rejected_input.text)
        self.assertEqual(rejected_input.json()['sampleVerification']['status'], 'failed')
        self.assertTrue(draft['deliveryChecks'])
        generated_starter = draft['project']['tasks'][0]
        receiver, parser, call_main, *after_main, end = generated_starter['activities']
        confirm = after_main[-1]
        self.assertEqual([parser['type'], call_main['type']], ['json', 'call_task'])
        main = next(item for item in draft['project']['tasks'] if item['id'] == call_main['config']['taskId'])
        calls = [item for item in main['activities'] if item['type'] == 'call_task']
        publication = next(item for item in draft['project']['tasks'] if item['name'] == 'Publication')
        publisher = next(item for item in publication['activities'] if item['type'] == 'pubsub')
        transformation = next(item for item in draft['project']['tasks'] if item['name'] == 'Transformation')
        mapping = next(item for item in calls if item['config']['taskId'] == transformation['id'])
        self.assertEqual((receiver['config']['acknowledgeMode'], receiver['config']['maxMessages']), ('Client', 1))
        self.assertEqual(mapping['config']['inputMappings'], {'payload': '${input}'})
        self.assertTrue(publisher['config']['waitForDelivery'])
        self.assertEqual(confirm['config']['inputMappings'], {'ackId': '${activities.EMS-Queue-Receiver.output.ackId}'})
        self.assertEqual(confirm['type'], 'confirm')
        self.assertIn((confirm['id'], end['id']), [(edge['source'], edge['target']) for edge in generated_starter['transitions']])
        self.assertEqual(end['type'], 'end')
        project = Project.model_validate_json((folder / 'project.json').read_text(encoding='utf-8'))
        starter, mapper_task = project.tasks
        generated_rules = next(item['config']['mappings'] for item in transformation['activities'] if item['type'] == 'mapper')
        self.assertEqual(mapper_task.activities[2].config['mappings'], generated_rules)
        self.assertEqual(len(generated_rules), 30)
        self.assertEqual(starter.activities[1].config['inputMappings'], {'payload': '${last.body}'})
        schema_validator = etree.XMLSchema(etree.parse(str(folder / 'order-settlement.xsd')))
        expected = etree.parse(str(folder / 'expected-order.xml')).getroot()

        def check_document(document):
            xml = etree.fromstring(document.encode())
            schema_validator.assertValid(xml)
            self.assertEqual(len(xml), 30)
            for actual, expected_field in zip(xml, expected):
                self.assertEqual(actual.tag, expected_field.tag)
                self.assertEqual(Decimal(actual.text) if actual.tag == 'CasesEquivalent' else actual.text,
                                 Decimal(expected_field.text) if actual.tag == 'CasesEquivalent' else expected_field.text)

        check_document(draft['sampleVerification']['output'])
        properties = {item.key: item.value for item in project.properties['local']}
        resources = {item.id: item for item in project.resources}
        for item in resources.values():
            item.config['mode'] = 'memory'

        async def run(debug, publish_fails=False):
            runtime = WorkflowRuntime()
            receiver = starter.activities[0]
            await runtime.messaging('ems', {
                'operation': 'queue_sender', 'resourceId': receiver.config['resourceId'],
                'queue': properties['orders.ems.queue'], 'message': payload,
            }, {'resources': resources, 'properties': properties, 'context': {}, 'last': {}})
            if debug:
                debugger = DebugManager(runtime)
                session = debugger.start(project, starter.id, {}, resources, properties, [])['sessionId']
                config = runtime.resolve(receiver.config, {'properties': properties})
                outbound = await runtime.messaging('ems', config, {
                    'resources': resources, 'properties': properties, 'context': {}, 'last': {},
                })
                view = await debugger.trigger_event(session, outbound)
                self.assertEqual(view['status'], 'listening', view.get('logs'))
                self.assertTrue(view['output']['confirmed'])
            else:
                if publish_fails:
                    original = runtime.messaging

                    async def fail_publish(technology, config, context):
                        if technology == 'pubsub':
                            self.assertTrue(config['waitForDelivery'])
                            raise RuntimeError('Synthetic broker rejection')
                        return await original(technology, config, context)

                    with patch.object(runtime, 'messaging', side_effect=fail_publish):
                        executed = await runtime.run(starter, {}, resources, properties, project=project)
                    self.assertEqual(executed.status, 'failed')
                    self.assertEqual(len(runtime.acknowledgements), 1)
                    self.assertNotIn('Confirm-EMS-Message', executed.activity_outputs)
                    return
                executed = await runtime.run(starter, {}, resources, properties, project=project)
                self.assertEqual(executed.status, 'completed', executed.logs)
                self.assertTrue(executed.output['confirmed'])
            self.assertFalse(runtime.acknowledgements)
            messages = [message for key, queue in runtime.messages.items() if key.startswith('pubsub:') for message in queue]
            self.assertEqual(len(messages), 1)
            check_document(messages[0]['data'])

        for debugging in (False, True):
            with self.subTest(debugging=debugging):
                asyncio.run(run(debugging))
        asyncio.run(run(False, publish_fails=True))
        # Provider-free tests of the exact generated transformation in both archives.
        exported = project.model_dump()
        exported['tasks'] = [{**mapper_task.model_dump(), 'id': 'main'}]
        exported['active_task_id'] = 'main'
        for compiler in (engine_python_files, raw_python_files):
            with self.subTest(archive=compiler.__name__):
                check_document(PythonMapperParityTests().exported_result(compiler, exported, json.loads(payload))['document'])

    def test_confirmed_delivery_handles_multiple_publishers_and_rejects_unsafe_paths(self):
        from app.ai_builder import apply_confirmed_delivery, confirmed_delivery_requested, local_proposal

        self.assertTrue(confirmed_delivery_requested('Publish to Pub/Sub.\r\nDelivery policy: confirmed\r\n'))
        self.assertFalse(confirmed_delivery_requested('Delivery policy: unconfirmed'))
        proposal = local_proposal('Use an EMS queue to receive orders, publish to Kafka, and send message to PubSub.', 'project')
        apply_confirmed_delivery(proposal)
        starter = proposal['project']['tasks'][0]
        receiver, kafka, pubsub, confirm, end = starter['activities']
        self.assertEqual((receiver['type'], confirm['type'], end['type']), ('ems', 'confirm', 'end'))
        self.assertTrue(kafka['config']['waitForDelivery'] and pubsub['config']['waitForDelivery'])
        self.assertEqual([(edge['source'], edge['target']) for edge in starter['transitions']],
                         [(left['id'], right['id']) for left, right in zip(starter['activities'], starter['activities'][1:])])
        candidate = local_proposal('Create an EMS receiver, publish to Kafka, then publish to Pub/Sub.', 'project')
        task = candidate['project']['tasks'][0]
        task['transitions'].append({'id': 'alternate', 'source': task['activities'][0]['id'],
                                    'target': task['activities'][-1]['id'], 'type': 'success_condition', 'condition': 'true'})
        with self.assertRaisesRegex(ValueError, 'linear success path'):
            apply_confirmed_delivery(candidate)

        jms = apply_confirmed_delivery(local_proposal('Create a JMS receiver and publish to Kafka.', 'project'))
        self.assertEqual(jms['project']['resources'][0]['type'], 'jms')
        self.assertEqual(jms['project']['tasks'][0]['activities'][-2]['id'], 'Confirm-JMS-Message')

    def test_model_assisted_build_compiles_delivery_locally_and_keeps_sample_out_of_provider_request(self):
        from app.ai_builder import local_proposal

        folder = Path(__file__).resolve().parents[2] / 'frontend/public/samples/ai-ems-pubsub'
        spec = (folder / 'requirement.txt').read_text(encoding='utf-8').replace(
            'Publish to Pub/Sub.', 'Publish to Kafka, log, then publish to Pub/Sub.')
        raw_design = local_proposal(spec, 'project')
        provider_mapping = next(item for task in raw_design['project']['tasks'] for item in task['activities']
                                if item['type'] in ('mapper', 'transform'))
        provider_mapping['type'] = 'native_map'
        requests = []
        base_client = httpx.AsyncClient

        def mock_provider(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={'output': [{'content': [{'type': 'output_text', 'text': json.dumps(raw_design)}]}]})

        with patch.dict(os.environ, {'OPENAI_API_KEY': 'mock-provider-key'}), patch(
                'app.ai_builder.httpx.AsyncClient', side_effect=lambda **kwargs: base_client(
                    transport=httpx.MockTransport(mock_provider), **kwargs)):
            result = TestClient(app).post('/api/ai/generate', json={
                'scope': 'project', 'requirement': spec,
                'samples': [{'name': 'order.json', 'content': (folder / 'source-order.json').read_text(),
                             'expected': {'format': 'xml', 'content': (folder / 'expected-order.xml').read_text()
                                 .replace('<OrderSettlement>', '<OrderSettlement><!--local-expected-output-marker-->')}}],
                'design_assets': [asset(name, (folder / name).read_bytes()).model_dump()
                                  for name in ('source-order.schema.json', 'order-settlement.xsd', 'order-mapping.xlsx')],
            })
        self.assertEqual(result.status_code, 200, result.text)
        proposal = result.json()
        self.assertFalse(any(item['type'] == 'native_map' for task in proposal['project']['tasks']
                             for item in task['activities']))
        self.assertEqual(proposal['sampleResults'][0]['status'], 'passed', proposal['sampleResults'][0])
        self.assertTrue(proposal['sampleResults'][0]['expectedMatched'])
        self.assertNotIn('ORD-10482', json.dumps(requests))
        self.assertNotIn('local-expected-output-marker', json.dumps(requests))
        self.assertNotIn('DiscountTotalCents', json.dumps(requests))
        publication = next(item for item in proposal['project']['tasks'] if item['name'] == 'Publication')
        kafka, pubsub = (item for item in publication['activities'] if item['type'] in ('kafka', 'pubsub'))
        renderer = next(item for item in publication['activities'] if item['type'] == 'xml')
        self.assertTrue(kafka['config']['waitForDelivery'] and pubsub['config']['waitForDelivery'])
        self.assertEqual(renderer['config']['inputMappings']['value'], '${input.value.document}')
        wire = '${activities.' + renderer['id'] + '.output.content}'
        self.assertEqual(kafka['config']['inputMappings']['message'], wire)
        self.assertEqual(pubsub['config']['inputMappings']['data'], wire)

    def test_schema_paths_and_workbook_are_validated(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'order.xsd').write_bytes(schema('Order', 'item'))
            (root / 'delivery.xsd').write_bytes(schema('Delivery', 'product'))
            (root / 'mapping.xlsx').write_bytes(workbook())
            design = prepare_assets(REQUIREMENT, project_root=root)
            self.assertEqual(design['workbookRows'], 1)
            self.assertEqual(design['rules'][0]['source'], '${last.Order.item}')
            with self.assertRaisesRegex(ValueError, 'Attach order.xsd'):
                prepare_assets(REQUIREMENT.replace('order.xsd', '../order.xsd'), project_root=root)
            (root / 'mapping.xlsx').write_bytes(workbook(source='Order.doesNotExist'))
            with self.assertRaisesRegex(ValueError, 'row 2.*unknown'):
                prepare_assets(REQUIREMENT, project_root=root)

    def test_model_free_project_separates_a_multi_step_delivery(self):
        from app.ai_build_assets import attach_mapping
        from app.ai_builder import _review_proposal, local_proposal

        document = {'type': 'object', 'properties': {'id': {'type': 'string'}}, 'required': ['id']}
        assets = [asset('source.schema.json', json.dumps(document).encode()), asset('target.schema.json', json.dumps(document).encode()),
                  asset('mapping.xlsx', workbook('id', 'id', transform='Uppercase'))]
        spec = ('Map source schema "source.schema.json" to target schema "target.schema.json" with the attached workbook. '
                'Read a file. Source path: "in/orders.json". File write. Target path: "out/orders.json". '
                'Then publish to Kafka. Target topic: "orders".')
        bundle = prepare_assets(spec, assets)
        self.assertEqual((bundle['workbookRows'], bundle['rules'][0]['functions']), (1, ['upperCase']))
        proposal = _review_proposal(attach_mapping(local_proposal(spec, 'project'), bundle))['project']
        main, mapping_task, delivery = proposal['tasks']
        self.assertEqual([node['config']['taskId'] for node in main['activities'] if node['type'] == 'call_task'], [mapping_task['id'], delivery['id']])
        self.assertEqual([node['type'] for node in delivery['activities']], ['start', 'file', 'kafka', 'end'])
        self.assertEqual(delivery['activities'][1]['config']['path'], 'out/orders.json')
        self.assertEqual(delivery['activities'][2]['config']['topic'], 'orders')
        self.assertEqual(delivery['activities'][1]['config']['inputMappings']['textContent'], '${input.document}')
        self.assertEqual(delivery['activities'][2]['config']['inputMappings']['message'], '${input.document}')

    def test_includes_bundled_project_schema_dependencies(self):
        primary = b'''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:include schemaLocation="types.xsd"/><xs:element name="Order" type="OrderType"/>
        </xs:schema>'''
        dependency = SchemaAsset(id='types', name='types.xsd', content='''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:complexType name="OrderType"><xs:sequence><xs:element name="item" type="xs:string"/></xs:sequence></xs:complexType>
        </xs:schema>''')
        unused = SchemaAsset(id='unused', name='unused.xsd', content=schema('Unused', 'ignore').decode())
        bundle = prepare_assets(REQUIREMENT, [asset('order.xsd', primary), asset('delivery.xsd', schema('Delivery', 'product')),
                                               asset('mapping.xlsx', workbook())], [dependency, unused])
        self.assertEqual([item['name'] for item in bundle['schemas']], ['order.xsd', 'delivery.xsd', 'types.xsd'])

    def test_rejects_external_json_schema_references(self):
        source = b'{"type":"object","properties":{"id":{"$ref":"https://example.invalid/schema.json"}}}'
        target = b'{"type":"object","properties":{"id":{"type":"string"}}}'
        spec = 'Source schema "source.schema.json", target schema "target.schema.json". Map the fields.'
        with self.assertRaisesRegex(ValueError, 'must use local JSON Schema references'):
            prepare_assets(spec, [asset('source.schema.json', source), asset('target.schema.json', target)])
        paths = references('Source schema "schema.json" and source file "orders.json"; target schema "result.schema.json".')
        self.assertEqual([name for name, _ in paths], ['schema.json', 'result.schema.json'])

    def test_generates_an_executable_project_from_xsds_and_workbook(self):
        from app.raw_python import engine_python_files, raw_python_files
        from tests.test_python_mapper_parity import PythonMapperParityTests

        assets = [asset('order.xsd', schema('Order', 'item')), asset('delivery.xsd', schema('Delivery', 'product')),
                  asset('mapping.xlsx', workbook(transform='Trim'))]
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            reply = TestClient(app).post('/api/ai/generate', json={
                'requirement': REQUIREMENT, 'scope': 'project', 'design_assets': [item.model_dump() for item in assets]})
        self.assertEqual(reply.status_code, 200, reply.text)
        project = {'id': 'schema-driven-builder', **reply.json()['project']}
        router, main = project['tasks'][:2]
        child = next(item for item in project['tasks'] if item['name'] == 'Transformation')
        router['id'] = 'main'
        self.assertEqual([router['kind'], main['kind'], child['kind']], ['starter', 'subtask', 'subtask'])
        self.assertEqual(main['activities'][4]['config']['taskId'], child['id'])
        self.assertEqual(len(project['schemas']), 2)
        payload = {'body': '<Order><item> bolts </item></Order>'}
        parity = PythonMapperParityTests()
        output = '<Delivery><product>bolts</product></Delivery>'
        compose = next(item for item in child['activities'] if item['type'] == 'mapper')
        preview = TestClient(app).post('/api/mapper/test', json={'input': payload['body'],
            'mappings': compose['config']['mappings'], 'options': compose['config']})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['outputText'], output)
        expected = {'__httpResponse': True, 'headers': {'content-type': 'application/xml'}, 'statusCode': 200, 'body': output}
        publication = next(task for task in project['tasks'] if task['name'] == 'Publication')
        self.assertEqual([step['type'] for step in publication['activities']], ['start', 'xml', 'end'])
        self.assertEqual(publication['input_schema']['properties']['value']['properties']['document']
                         ['properties']['Delivery']['properties']['product']['type'], 'string')
        self.assertEqual(sum(step['config'].get('operation') == 'parse'
                             for task in project['tasks'] for step in task['activities']), 1)
        from app.models import Project
        from app.runtime import WorkflowRuntime

        async def check_task_boundaries():
            model = Project.model_validate(project)
            runtime = WorkflowRuntime()
            resources = {resource.id: resource for resource in model.resources}
            result = await runtime.run(model.tasks[0], payload, resources=resources, project=model)
            self.assertEqual(result.status, 'completed', result.logs)
            requests = ('Call-Main', 'Filters', 'Validation', 'Enrichment', 'Transformation', 'Publication')
            for name in requests:
                mapped = result.activity_outputs[name]['input']
                if name in ('Filters', 'Validation', 'Enrichment', 'Transformation'):
                    self.assertEqual(set(mapped), {'payload'}, name)
                    mapped = mapped['payload']
                self.assertEqual(mapped['request'], {'Order': {'item': ' bolts '}}, name)
            self.assertEqual(result.activity_outputs['Publication']['input']['value'],
                             {'document': {'Delivery': {'product': 'bolts'}}})
            source_id = next(item.id for item in model.schemas if item.name == 'order.xsd')
            target_id = next(item.id for item in model.schemas if item.name == 'delivery.xsd')
            self.assertEqual([task.activities[0].config['outputSchemaId'] for task in model.tasks[1:]],
                             [target_id if task.name == 'Publication' else source_id for task in model.tasks[1:]])

        asyncio.run(check_task_boundaries())
        parity.assert_studio(project, payload, expected)
        for compiler in (engine_python_files, raw_python_files):
            with self.subTest(archive=compiler.__name__):
                result = parity.exported_result(compiler, project, payload)
                self.assertEqual(result['statusCode'], 200)
                self.assertEqual(etree.fromstring(result['body'].encode()).findtext('product'), 'bolts')
