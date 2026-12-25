"""Plain-English transformation requests and attached mapping files drive the Transformation stage."""
import base64
import io
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.ai_language import understand
from app.main import app

REQUIREMENT = (
    'Consume JSON orders from the Kafka topic orders.created. Skip orders where status is CANCELLED and reject orders without an orderId. '
    'Map the orders into the target structure provided in excel sheet and send the orders to Gcp Pubsub topic orders.pubsub.mao.topic '
    'Retry 3 times every 10 Minutes on timeouts. Send failures to the dead letter topic orders.dlq.')


def xsd(root, names):
    body = ''.join(f'<xs:element name="{name}" type="xs:{kind}"/>' for name, kind in names)
    return (f'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="{root}"><xs:complexType><xs:sequence>{body}'
            '</xs:sequence></xs:complexType></xs:element></xs:schema>').encode()


def workbook(rows, header=('Source Field', 'Target Field', 'Transformation Rule')):
    book = Workbook()
    book.active.title = 'Field Mappings'
    for row in (header, *rows):
        book.active.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def asset(name, content):
    return {'name': name, 'content': base64.b64encode(content).decode()}


ROWS = [('Order.orderId', 'SalesOrder.Number', 'Copy'), ('Order.customerName', 'SalesOrder.Customer', 'Uppercase')]
FILES = {
    'design_assets': [
        asset('source-order.xsd', xsd('Order', [('orderId', 'string'), ('status', 'string'), ('customerName', 'string')])),
        asset('target-sales-order.xsd', xsd('SalesOrder', [('Number', 'string'), ('Customer', 'string')])),
        asset('order-field-mapping.xlsx', workbook(ROWS))],
    'design_file_roles': {'source_schema': 'source-order.xsd', 'target_schema': 'target-sales-order.xsd',
                          'mapping_workbooks': ['order-field-mapping.xlsx']}}


def stage(proposal, name):
    return next(task for task in proposal['project']['tasks'] if task['name'] == name)


def mappers(proposal):
    return [a for a in stage(proposal, 'Transformation')['activities'] if a['type'] == 'mapper']


class DetectionTests(unittest.TestCase):
    def ask(self, phrase):
        return understand(f'Consume orders from the Kafka topic a.in. {phrase}. Send to the Kafka topic b.out.')

    def test_transformation_wordings(self):
        for phrase in ('Map the orders', 'Mapping is required', 'Transform each order', 'Do the transformation', 'Convert orders to the partner layout',
                       'Translate the order', 'Reshape the message', 'Restructure the document', 'Reformat the orders', 'Normalize the records',
                       'Change the order structure', 'Turn each order into a sales order', 'Send it in the target format', 'Transfrom the orders'):
            u = self.ask(phrase)
            self.assertTrue(u['transformation'] and not u['transformation']['formatOnly'], phrase)
            self.assertEqual([s['system'] for s in u['sources'] + u['destinations']], ['kafka', 'kafka'], phrase)

    def test_other_wordings_do_not_ask_for_a_transformation(self):
        for phrase in ('Do not transform the message', 'Send it without any mapping', 'Follow the conversion rate', 'Log the order'):
            self.assertIsNone(self.ask(phrase)['transformation'], phrase)
        self.assertTrue(self.ask('Convert the payload to XML')['transformation']['formatOnly'])

    def test_mapping_document_is_not_a_system(self):
        for phrase, document in (('Map the orders into the target structure provided in excel sheet', 'workbook'),
                                 ('Transform the orders according to the workbook', 'workbook'),
                                 ('Convert orders as per the attached spreadsheet', 'workbook'),
                                 ('Data mapping is in the excel file', 'workbook'),
                                 ('Do the transformation based on the XSD', 'schema'),
                                 ('Map orders to sales orders using the mapping document', 'file')):
            u = self.ask(phrase)
            self.assertEqual(u['transformation']['document'], document, phrase)
            self.assertEqual([s['system'] for s in u['sources'] + u['destinations']], ['kafka', 'kafka'], phrase)
            self.assertEqual(u['mappings'], [], phrase)

    def test_excel_as_source_or_destination_is_kept(self):
        u = understand('Read the Excel workbook orders.xlsx from the folder /in, transform the rows and insert them into Postgres')
        self.assertEqual([s['system'] for s in u['sources']], ['excel'])
        u = understand('Consume orders from Kafka topic a, transform them and write them to an Excel workbook')
        self.assertEqual([d['system'] for d in u['destinations']], ['excel'])


class RuleColumnTests(unittest.TestCase):
    def rows(self, header, rows):
        from app.ai_build_assets import _workbook
        return [row[1:] for row in _workbook(workbook(rows, header), '', {'filters': [], 'validations': []})]

    def test_rule_column_titles_are_not_ignored(self):
        for title in ('Rule', 'Mapping Rule', 'Transformation Logic', 'Logic', 'Rules'):
            for names in (('Source Field', 'Target Field'), ('Source', 'Target')):
                self.assertEqual(self.rows((*names, title), [('a', 'b', 'Uppercase')]), [('a', 'b', 'Uppercase')], (names, title))

    def test_a_standard_rule_column_wins_and_rule_numbers_are_not_rules(self):
        self.assertEqual(self.rows(('Source Field', 'Rule', 'Target Field', 'Transformation'), [('a', 'BR-1', 'b', 'Trim')]), [('a', 'b', 'Trim')])
        self.assertEqual(self.rows(('Source Field', 'Target Field', 'Rule'), [('a', 'b', 1)]), [('a', 'b', '')])


class BuildTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'OPENAI_API_KEY': ''})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)

    def post(self, path, **body):
        response = self.client.post(path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def check(self, proposal):
        [mapper] = mappers(proposal)
        self.assertEqual({rule['target']: rule['source'] for rule in mapper['config']['mappings']},
                         {'SalesOrder.Number': '${Transformation-Start.Order.orderId}', 'SalesOrder.Customer': '${Transformation-Start.Order.customerName}'})
        # Rules name "status"; the document has an Order root.
        self.assertIn('Order.status', str(stage(proposal, 'Filters')['transitions']))
        self.assertIn('Order.orderId', str(stage(proposal, 'Validation')['transitions']))
        verification = proposal['verification']
        self.assertEqual(verification['passed'], verification['total'])
        self.assertFalse([issue for issue in verification['issues'] if 'Sample failed' in issue])

    def test_every_stage_carries_the_attached_structure(self):
        for built in (self.post('/api/ai/generate', requirement=REQUIREMENT, scope='project', router_framework=True, **FILES),
                      self.post('/api/ai/understand/build', understanding=understand(REQUIREMENT), **FILES)):
            schemas = {schema['name']: schema['id'] for schema in built['project']['schemas']}
            self.assertEqual(set(schemas), {'source-order.xsd', 'target-sales-order.xsd'})
            source, target = schemas['source-order.xsd'], schemas['target-sales-order.xsd']
            for name in ('Main', 'Filters', 'Validation', 'Enrichment', 'Transformation', 'Publication'):
                task = stage(built, name)
                root, schema = ('SalesOrder', target) if name == 'Publication' else ('Order', source)
                self.assertTrue(task['input_schema']['properties'][root]['properties'], name)
                self.assertEqual(task['activities'][0]['config']['outputSchemaId'], schema, name)
            ends = {name: next(a for a in stage(built, name)['activities'] if a['id'].endswith('-End'))['config'].get('outputSchemaId')
                    for name in ('Filters', 'Validation', 'Enrichment', 'Transformation')}
            self.assertEqual(ends, {'Filters': source, 'Validation': source, 'Enrichment': source, 'Transformation': target})
            self.assertNotIn('input.request', str(built['project']['tasks']))

    def test_plain_field_names_match_qualified_schema_names(self):
        fields = [('order_id', 'string'), ('order_status', 'string'), ('payment_status', 'string'), ('customerName', 'string')]
        rows = [('Order.order_id', 'SalesOrder.Number', 'Copy'), ('Order.customerName', 'SalesOrder.Customer', 'Uppercase')]
        files = {**FILES, 'design_assets': [asset('source-order.xsd', xsd('Order', fields)), FILES['design_assets'][1],
                                            asset('order-field-mapping.xlsx', workbook(rows))]}
        built = self.post('/api/ai/generate', requirement=REQUIREMENT, scope='project', router_framework=True, **files)
        self.assertIn('${input.Order.order_status}', str(stage(built, 'Filters')['transitions']))
        self.assertIn('${input.Order.order_id}', str(stage(built, 'Validation')['transitions']))
        self.assertFalse([issue for issue in built['verification']['issues'] if 'Sample failed' in issue])
        read = self.post('/api/ai/understand', requirement=REQUIREMENT.replace('where status', 'where colour'), **files)
        self.assertIn('colour is not in the source schema', ' '.join(read['mapping']['notes']))

    def test_a_rule_field_can_be_chosen_from_the_schema(self):
        fields = [('order_id', 'string'), ('state', 'string'), ('customerName', 'string')]
        files = {**FILES, 'design_assets': [asset('source-order.xsd', xsd('Order', fields)), FILES['design_assets'][1],
                                            asset('order-field-mapping.xlsx', workbook([('Order.order_id', 'SalesOrder.Number', 'Copy')]))]}
        literal = 'Receive JSON from Kafka topic orders.in.\nParse JSON.\nSkip orders where status is CANCELLED.\nPublish to Kafka topic orders.out.'
        for requirement in (REQUIREMENT, literal):
            first = self.post('/api/ai/generate', requirement=requirement, scope='project', router_framework=True, **files)
            row = next(item for item in first['ruleFields'] if item['field'] == 'status')
            self.assertFalse(row['known'])
            self.assertIn('Order.state', first['sourceFields'])
            fixed = self.post('/api/ai/generate', requirement=requirement, scope='project', router_framework=True,
                              rule_fields={'status': 'Order.state'}, **files)
            row = next(item for item in fixed['ruleFields'] if item['field'] == 'status')
            self.assertEqual((row['path'], row['known']), ('Order.state', True))
            self.assertIn('${input.Order.state}', str(stage(fixed, 'Filters')['transitions']))
            self.assertFalse([test for test in fixed.get('generatedRuleTests', []) if test['status'] == 'failed'])
        built = self.post('/api/ai/understand/build', understanding=understand(REQUIREMENT), rule_fields={'status': 'Order.state'}, **files)
        self.assertIn('${input.Order.state}', str(stage(built, 'Filters')['transitions']))

    def test_an_ambiguous_rule_field_offers_the_schema_fields(self):
        fields = [('orderId', 'string'), ('order_status', 'string'), ('payment_status', 'string'), ('customerName', 'string')]
        # Neither name is qualified by the "Purchase" record, so a person has to choose.
        rows = [('Purchase.orderId', 'SalesOrder.Number', 'Copy'), ('Purchase.customerName', 'SalesOrder.Customer', 'Copy')]
        files = {**FILES, 'design_assets': [asset('source-order.xsd', xsd('Purchase', fields)), FILES['design_assets'][1],
                                            asset('order-field-mapping.xlsx', workbook(rows))]}
        body = {'requirement': REQUIREMENT, 'scope': 'project', 'router_framework': True, **files}
        response = self.client.post('/api/ai/generate', json=body)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIsInstance(response.json()['detail'], str)
        choice = response.json()['ruleField']
        self.assertEqual((choice['field'], choice['suggested']), ('status', ['Purchase.order_status', 'Purchase.payment_status']))
        self.assertIn('Purchase.orderId', choice['fields'])
        self.assertEqual(self.client.post('/api/ai/generate', json={**body, 'rule_fields': {'status': 'Purchase.order_status'}}).status_code, 200)

    def test_rule_fields_are_described_without_schemas(self):
        built = self.post('/api/ai/generate', requirement=REQUIREMENT, scope='project', router_framework=True)
        for name in ('Main', 'Filters', 'Validation', 'Enrichment', 'Transformation'):
            self.assertEqual(list(stage(built, name)['input_schema']['properties']['request']['properties']), ['orderId', 'status'], name)

    def test_workbook_only_rule_field_joins_the_source_structure(self):
        files = {'design_assets': [asset('mapping.xlsx', workbook(ROWS))], 'design_file_roles': {'mapping_workbooks': ['mapping.xlsx']}}
        built = self.post('/api/ai/generate', requirement=REQUIREMENT, scope='project', router_framework=True, **files)
        self.assertIn('${input.request.Order.status}', str(stage(built, 'Filters')['transitions']))
        self.assertIn('status', stage(built, 'Filters')['input_schema']['properties']['request']['properties']['Order']['properties'])
        self.assertIn('"status"', next(s for s in built['project']['schemas'] if s['name'].startswith('source'))['content'])

    def test_json_sample_runs_through_the_mapping_from_plain_english(self):
        # JSON messages usually omit the XSD root element.
        sample = {'name': 'order.json', 'content': '{"orderId": "7", "status": "NEW", "customerName": "Ana"}'}
        for requirement in (REQUIREMENT, 'Receive JSON from Kafka topic orders.in.\nPublish to Kafka topic orders.out.'):
            built = self.post('/api/ai/generate', requirement=requirement, scope='project', router_framework=True, samples=[sample], **FILES)
            [result] = built['sampleResults']
            self.assertEqual(result['status'], 'passed', result)
            self.assertIn('<Customer>ANA</Customer>', result['output'])
    def test_unchecked_workbook_is_named(self):
        files = {**FILES, 'design_file_roles': {'mapping_workbooks': []}}
        response = self.client.post('/api/ai/generate', json={'requirement': REQUIREMENT, 'scope': 'project', 'router_framework': True, **files})
        self.assertEqual(response.status_code, 422)
        self.assertIn('order-field-mapping.xlsx is attached but not included', response.text)
    def test_explanation_shows_the_workbook_mapping_and_builds_it(self):
        read = self.post('/api/ai/understand', requirement=REQUIREMENT, **FILES)
        self.assertTrue(read['ready'])
        self.assertEqual(read['mapping']['workbooks'], ['order-field-mapping.xlsx'])
        self.assertEqual(read['mapping']['rows'][1], {'source': 'Order.customerName', 'target': 'SalesOrder.Customer', 'rule': 'Uppercase'})
        self.assertEqual(read['understanding']['rules'][1]['field'], 'status')
        self.check(self.post('/api/ai/understand/build', understanding=read['understanding'], **FILES))

    def test_generate_design_preview_uses_the_workbook(self):
        self.check(self.post('/api/ai/generate', requirement=REQUIREMENT, scope='project', router_framework=True, **FILES))

    def test_follow_up_instruction_keeps_the_workbook(self):
        read = self.post('/api/ai/understand', requirement=REQUIREMENT, **FILES)
        refined = self.post('/api/ai/understand/refine', understanding=read['understanding'], instruction='also log failures', rebuild=True, **FILES)
        self.assertEqual(refined['mapping']['total'], 2)
        self.check(refined['proposal'])

    def test_workbook_alone_defines_both_structures(self):
        rows = [('orderId', 'number', 'Copy'), ('status', 'state', 'Copy'), ('customerName', 'customer', 'Uppercase')]
        files = {'design_assets': [asset('mapping.xlsx', workbook(rows))], 'design_file_roles': {'mapping_workbooks': ['mapping.xlsx']}}
        read = self.post('/api/ai/understand', requirement=REQUIREMENT, **files)
        self.assertEqual(read['mapping']['total'], 3, read['mapping'])
        self.assertEqual(len(mappers(self.post('/api/ai/understand/build', understanding=read['understanding'], **files))), 1)
        self.assertEqual(len(mappers(self.post('/api/ai/generate', requirement=REQUIREMENT, scope='project', router_framework=True, **files))), 1)

    def test_missing_workbook_is_asked_for_and_the_step_is_kept(self):
        read = self.post('/api/ai/understand', requirement=REQUIREMENT)
        [question] = read['understanding']['openQuestions']
        self.assertEqual(question['id'], 'mapping-files')
        self.assertFalse(read['ready'])
        blocked = self.client.post('/api/ai/understand/build', json={'understanding': read['understanding']})
        self.assertEqual(blocked.status_code, 409)
        # Attaching the file answers the question; so does continuing without it.
        self.check(self.post('/api/ai/understand/build', understanding=read['understanding'], **FILES))
        built = self.post('/api/ai/understand/build', understanding=read['understanding'], answers={'mapping-files': question['suggestions'][0]})
        self.assertEqual(len(mappers(built)), 1)
        self.assertIn('mapping workbook is not attached', ' '.join(built['planningDecisions']))

    def test_invalid_workbook_is_reported_without_hiding_the_interpretation(self):
        files = {**FILES, 'design_assets': [*FILES['design_assets'][:2], asset('order-field-mapping.xlsx', workbook([('Order.nope', 'SalesOrder.Number', 'Copy')]))]}
        read = self.post('/api/ai/understand', requirement=REQUIREMENT, **files)
        self.assertIn('nope', read['mapping']['error'])
        self.assertEqual(self.client.post('/api/ai/understand/build', json={'understanding': read['understanding'], **files}).status_code, 422)

    def test_convert_wording_adds_the_step_to_a_literal_design(self):
        for verb in ('Convert', 'Transform', 'Reshape'):
            built = self.post('/api/ai/generate', scope='project', router_framework=True,
                              requirement=f'Receive JSON from Kafka topic orders.in. {verb} the orders into the partner layout. Publish to Kafka topic orders.out.')
            self.assertEqual(len(mappers(built)), 1, verb)
        plain = self.post('/api/ai/generate', scope='project', router_framework=True,
                          requirement='Receive JSON from Kafka topic orders.in. Publish to Kafka topic orders.out.')
        self.assertEqual(mappers(plain), [])


if __name__ == '__main__':
    unittest.main()
