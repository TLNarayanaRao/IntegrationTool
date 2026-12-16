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
