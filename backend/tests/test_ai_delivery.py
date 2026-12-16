import asyncio
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from app.ai_build_service import build_design
from app.ai_delivery import extract_delivery
from app.models import AIBuildRequest, Project
from app.runtime import WorkflowRuntime
from backend.tests.test_ai_build_assets import asset


class DeliveryTests(unittest.TestCase):
    source = {'lines': [{'qty': 3, 'price': 12.5}, {'qty': 2, 'price': 2.5}, {'qty': 4, 'price': 5.0}]}
    target = {'shipment': {'items': [{'net': 37.5}, {'net': 5.0}, {'net': 20.0}]}}
    prompt = 'Receive JSON from Kafka topic orders.in. '

    def design(self, instruction, plan=None):
        assets = []
        if plan is not None:
            instruction = ('Parse JSON. Use source schema "source.json", target schema "target.json" '
                           'and workbook "mapping.xlsx". ' + instruction)
            book = Workbook()
            book.active.append(['Source', 'Target', 'Transformation Rule'])
            book.active.append(['lines.qty', 'shipment.items.net', 'ROUND(${lines.qty} * ${lines.price}, 2)'])
            if plan:
                sheet = book.create_sheet('Delivery Plan')
                sheet.append(['Collection', 'Batch Size'])
                sheet.append(plan)
            stream = BytesIO()
            book.save(stream)
            book.close()
            assets = [asset('source.json', json.dumps(self.source).encode()),
                      asset('target.json', json.dumps(self.target).encode()), asset('mapping.xlsx', stream.getvalue())]
        request = AIBuildRequest(scope='project', requirement=self.prompt + instruction, design_assets=assets)
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}):
            result = asyncio.run(build_design(request))
        return Project.model_validate({'id': 'qa-delivery', **result['project']})

    def test_batch_mapping_and_order(self):
        for instruction, plan in [('Send to GCP Pub/Sub topic orders.out.', ['shipment.items', 2]),
                                  ('Publish each record in batches of 2 to GCP Pub/Sub topic orders.out.', [])]:
            with self.subTest(instruction=instruction):
                project = self.design(instruction, plan)
                router = project.tasks[0]
                self.assertEqual(router.activities[0].type, 'kafka')
                self.assertEqual(len(project.test_suites['AI Delivery checks']['cases']), 7)
                self.assertEqual(len(project.test_suites['AI Failure checks']['cases']), 3)
                runtime = WorkflowRuntime()
                execute = runtime.execute
                event = {'messages': [{'data': json.dumps(self.source)}],
                         'ackId': runtime.register_acknowledgement('kafka', 'fixture')}
                sent = []

                async def capture(activity, ctx):
                    if activity.id == router.activities[0].id:
                        return event
                    if activity.type == 'pubsub':
                        sent.append(runtime.resolve_activity_config(activity, ctx)['data'])
                        return {'sent': True}
                    if activity.type == 'confirm':
                        sent.append('confirm')
                    return await execute(activity, ctx)

                with patch.object(runtime, 'execute', side_effect=capture):
                    result = asyncio.run(runtime.run(router, event, resources={r.id: r for r in project.resources},
                                                     project=project))
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(sent, [[{'net': 37.5}, {'net': 5.0}], [{'net': 20.0}], 'confirm'])

    def test_invalid_delivery_plans(self):
        for instruction, plan, reason in [
            ('Send to Kafka topic target.', ['shipment.items.net', 2], 'repeating target'),
            ('Send to Kafka topic target.', ['shipment.items', 0], 'row 2'),
            ('Send each item in other to Kafka topic target.', ['shipment.items', 1], 'conflicts'),
            ('Send each item to Kafka topic target.', None, 'Name the collection'),
            ('Send each row in orders to Kafka topic target in batches of 10.', None, 'before the destination'),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.design(instruction, plan)

    def test_plain_english_and_explicit_handler(self):
        project = self.design('For each record in orders, send it to EMS queue orders.out.')
        self.assertEqual(project.tasks[-1].groups[0].config['batchSize'], 1)
        self.assertEqual(project.tasks[0].activities[1].type, 'json')
        self.assertIsNone(extract_delivery('Map each record in orders to items.')[1])
        guarded = self.design('Parse JSON. Send to Kafka topic target. Add automatic exception handling.')
        self.assertFalse(guarded.tasks[-1].groups)
        self.assertEqual(sum(a.type == 'catch' for a in guarded.tasks[0].activities), 1)
