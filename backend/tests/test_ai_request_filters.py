import asyncio
import base64
from io import BytesIO
import json
import os
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from app.ai_build_service import AIBuildRequest, build_design
from app.ai_build_stages import inline_rules
from app.models import Project
from app.runtime import WorkflowRuntime


def asset(name, data):
    return {'name': name, 'content': base64.b64encode(data).decode()}


def filters(condition):
    book = Workbook()
    book.active.title = 'Filters'
    book.active.append(['Condition', 'Message'])
    book.active.append([condition, 'Zero quantity'])
    buf = BytesIO()
    book.save(buf)
    book.close()
    return asset('rules.xlsx', buf.getvalue())


class RequestFilters(unittest.TestCase):
    rule = 'If orders.orderitem.qty=0 skip that request and end the flow.'
    xsd = b"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
      <xs:element name="orders"><xs:complexType><xs:sequence>
        <xs:element name="orderitem" maxOccurs="unbounded"><xs:complexType>
          <xs:sequence><xs:element name="qty" type="xs:int"/></xs:sequence>
        </xs:complexType></xs:element>
      </xs:sequence></xs:complexType></xs:element></xs:schema>"""

    def design(self, source, rule, workbook=False):
        files = [source]
        prompt = 'Host POST /orders using an HTTP Listener. '
        if workbook:
            files.append(filters(rule))
            prompt += 'Use the Filters worksheet.'
        else:
            prompt += rule
        request = AIBuildRequest(scope='project', router_framework=True, requirement=prompt, design_assets=files,
                                 design_file_roles={'source_schema': source['name']})
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            result = asyncio.run(build_design(request))
        self.assertEqual([r['outcome'] for r in result['generatedRuleTests']], ['accepted', 'filtered'])
        for row in result['generatedRuleTests']:
            self.assertIsInstance(json.loads(row['fixture'])['request']['orders']['orderitem'], list)
        return Project.model_validate({'id': 'orders-filter', **result['project']})

    def run_order(self, project, body, status):
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {'body': body}, project=project,
                                                   resources={r.id:r for r in project.resources}))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['statusCode'], status)
        if status == 204:
            self.assertFalse(any(log.get('taskId') == project.tasks[-1].id for log in result.logs))
        else:
            self.assertTrue(result.output['body'])

    def test_compound_acceptance_and_condition_first_rejection(self):
        prompt = ('Host POST /orders using a REST receiver. Parse JSON. Return JSON. '
                  'If order_status is paid AND qty > 0 then process it otherwise filter the record. '
                  'If amount is less than 0 then reject the order.')
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            design = asyncio.run(build_design(AIBuildRequest(
                scope='project', router_framework=True, requirement=prompt)))
        self.assertEqual([(r['outcome'], r['status']) for r in design['generatedRuleTests']],
                         [(case, 'passed') for case in ('accepted', 'filtered', 'validation-failed')])
        project = Project.model_validate({'id':'orders-policy', **design['project']})
        for status, qty, amount, code in [('paid', 1, 10, 200), ('paid', 0, 10, 204),
                                          ('open', 1, 10, 204), ('paid', 1, -1, 422)]:
            with self.subTest(status=status, qty=qty, amount=amount):
                self.run_order(project, {'order_status':status, 'qty':qty, 'amount':amount}, code)

    def test_negative_branch_decides_filter_or_validation(self):
        for clause, stage, code in [
                ('If qty > 0 then process it else reject the order.', 'Validations', 422),
                ('When qty > 0, process the order otherwise filter it.', 'Filters', 204)]:
            with self.subTest(clause=clause), patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
                self.assertEqual(inline_rules(clause)[1][0][0], stage)
                design = asyncio.run(build_design(AIBuildRequest(
                    scope='project', router_framework=True,
                    requirement='Host POST /orders using a REST receiver. Parse JSON. Return JSON. ' + clause)))
                project = Project.model_validate({'id':'orders-route', **design['project']})
                self.run_order(project, {'qty':1}, 200)
                self.run_order(project, {'qty':0}, code)

    def test_absent_fields_and_short_actions(self):
        prompt = ('Host POST /orders using a REST receiver. Parse JSON. Return JSON. '
                  'If qty <= 0 then do not process the order. If customerId is null or empty then reject.')
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            result = asyncio.run(build_design(AIBuildRequest(
                scope='project', router_framework=True, requirement=prompt)))
        project = Project.model_validate({'id':'required-id', **result['project']})
        for body, code in [({'qty':0}, 204), ({'qty':1}, 422), ({'qty':1,'customerId':None}, 422),
                           ({'qty':1,'customerId':''}, 422), ({'qty':1,'customerId':'C1'}, 200)]:
            with self.subTest(body=body):
                self.run_order(project, body, code)
        quoted = inline_rules('If note is "is null or empty" then reject the record.')[1]
        self.assertIn('"is null or empty"', quoted[0][1])

    def test_field_agnostic_filters_and_schema_binding(self):
        from app.ai_build_assets import prepare_assets
        from app.models import AIBuildAsset
        sample = {'Shipment':{'warehouse_code':'NY', 'isHazardous':True, 'lines':[{'unit_cost':7}]}}
        schema = AIBuildAsset(**asset('shipment.json',json.dumps(sample).encode()))
        for text, paths in [
            ('Warehouse code is not NY code then filter the record otherwise process it.', ['warehouse_code']),
            ('If is_hazardous is false then skip the message, otherwise process it.', ['isHazardous']),
            ('If lines.unitCost is below 5 then discard the record otherwise process it.', ['lines.unit_cost']),
            ('Process the request only if warehouse_code is NY and isHazardous is true.', ['warehouse_code','isHazardous']),
            ('If warehouse_code is NY and isHazardous is true then skip it otherwise process it.', ['warehouse_code','isHazardous']),
        ]:
            with self.subTest(text=text):
                _, rules=inline_rules(text)
                compiled=prepare_assets('Parse JSON.',[schema],declared_rules=rules)['stageRules']['Filters']
                self.assertEqual(len(compiled),1)
                for path in paths:
                    self.assertIn('${input.request.Shipment.'+path+'}',compiled[0][0])
        duplicate = {'A':{'item_code':'X'},'B':{'itemCode':'Y'}}
        # Exact spelling wins. With no exact spelling both alternatives need qualification.
        with self.assertRaisesRegex(ValueError, 'ambiguous field'):
            prepare_assets('Parse JSON.',[AIBuildAsset(**asset('duplicate.json',json.dumps(duplicate).encode()))],
                           declared_rules=inline_rules('If ITEMCODE is X then skip it.')[1])

    def test_topic_names_and_subscription_are_distinct(self):
        prompt = ('Read the data from topic name : T.ecom.gcp.pubsub.topic.v01. '
                  'Subscription ID: incoming.orders. Parse JSON. '
                  'Use the Kafka topic name which is T.ecom.mao.order.v01.')
        with patch.dict(os.environ, {'OPENAI_API_KEY':''}):
            result = asyncio.run(build_design(AIBuildRequest(scope='project',requirement=prompt)))
        steps = [a for t in result['project']['tasks'] for a in t['activities']]
        receiver = next(a['config'] for a in steps if a['type']=='pubsub')
        sender = next(a['config'] for a in steps if a['type']=='kafka')
        self.assertEqual(receiver['sourceTopic'],'T.ecom.gcp.pubsub.topic.v01')
        self.assertEqual(receiver['subscription'],'incoming.orders')
        self.assertNotIn('topic',receiver)
        self.assertEqual(sender['topic'],'T.ecom.mao.order.v01')

    def test_source_only_prompt_and_workbook(self):
        def order(qty):
            return {'orders': {'orderitem': [{'qty': 4}, {'qty': qty}]}}
        def xml(qty):
            return f'<orders><orderitem><qty>4</qty></orderitem><orderitem><qty>{qty}</qty></orderitem></orders>'
        for suffix, source, body in [('json', json.dumps(order(0)).encode(), order),
                                     ('xml', xml(0).encode(), xml), ('xsd', self.xsd, xml)]:
            for workbook in (True, False):
                with self.subTest(suffix=suffix, workbook=workbook):
                    p = self.design(asset('orders.' + suffix, source), 'orders.orderitem.qty=0' if workbook else self.rule, workbook)
                    self.run_order(p, body(0), 204)
                    self.run_order(p, body(3), 200)

    def test_multiple_fields_must_match_the_same_item(self):
        items = [{'qty': 0, 'status': 'OLD'}, {'qty': 3, 'status': 'NEW'}]
        order = {'orders': {'orderitem': items}}
        project = self.design(asset('orders.json', json.dumps(order).encode()),
                              'Skip requests when orders.orderitem.qty=0 and orders.orderitem.status is NEW.', True)
        self.run_order(project, order, 200)
        items[1]['qty'] = 0
        self.run_order(project, order, 204)

    def test_compact_conditions_and_bad_workbook(self):
        for text in (self.rule, 'orders.orderitem.qty=0 skip that request and end the flow',
                     'When orders.orderitem.qty equals zero, skip the request.'):
            self.assertEqual(inline_rules(text)[1][0][:2], ('Filters', '${input.request.orders.orderitem.qty} = 0'))
        with self.assertRaisesRegex(ValueError, 'rules.xlsx: Filters row 2'):
            self.design(asset('orders.xsd', self.xsd), 'orders.orderitem.qty=', True)
