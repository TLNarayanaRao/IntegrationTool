import asyncio
from io import BytesIO
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from app.ai_build_service import build_design
from app.ai_build_assets import inspect_assets
from app.ai_delivery import extract_delivery
from app.models import AIBuildRequest, Project
from app.runtime import WorkflowRuntime
from app.mypyunit import validate_suite, check_case, run_case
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

    def workbook_dispatch(self, prompt='', address='audit', rule=None):
        book = Workbook()
        book.active.title = 'Mappings'
        book.active.append(['Source', 'Target', 'Transformation Rule'])
        book.active.append(['lines.qty', 'shipment.items.net', rule or
                            'IFS(${lines.qty} >= 4, 40, ${lines.qty} >= 3, 30, TRUE, 20)'])
        book.active.append(['lines.qty', 'shipment.items.region',
                            'SWITCH(${lines.qty}, 2, "East", 3, "West", "Other")'])
        sheet = book.create_sheet('Destinations')
        sheet.append(['Transport', 'Destination'])
        sheet.append(['Kafka topic', 'orders.out'])
        sheet.append(['GCP Pub/Sub topic', address])
        sheet.append(['Kafka topic', 'archive'])
        sheet = book.create_sheet('Delivery Plan')
        sheet.append(['Collection', 'Batch Size'])
        sheet.append(['shipment.items', 2])
        buf = BytesIO()
        book.save(buf)
        book.close()
        target = {'shipment': {'items': [{'net': 10, 'region': 'Other'}]}}
        assets = [asset('source.json', json.dumps(self.source).encode()),
                  asset('target.json', json.dumps(target).encode()), asset('mapping.xlsx', buf.getvalue())]
        self.assertEqual(inspect_assets(assets)['mapping.xlsx'],
                         {'worksheets': ['Mappings'], 'ruleSheets': ['Destinations', 'Delivery Plan']})
        request = AIBuildRequest(scope='project', requirement=self.prompt + 'Parse JSON. Transform the document. ' + prompt,
                                 design_assets=assets)
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}):
            return asyncio.run(build_design(request))

    def test_workbook_ordered_batches_and_decisions(self):
        result = self.workbook_dispatch()
        self.assertEqual(json.loads(result['automaticSampleResult']['output'])['shipment']['items'],
                         [{'net': 30, 'region': 'West'}, {'net': 20, 'region': 'East'}, {'net': 40, 'region': 'Other'}])
        project = Project.model_validate({'id': 'workbook', **result['project']})
        pub = next(t for t in project.tasks if t.name == 'Publication')
        self.assertEqual([a.config['topic'] for a in pub.activities[1:-1]], ['orders.out', 'audit', 'archive'])
        self.assertEqual(pub.groups[0].member_activity_ids, [a.id for a in pub.activities[1:-1]])
        self.assertEqual(len(project.test_suites['AI Delivery checks']['cases']), 9)
        for suite in project.test_suites.values():
            for case in validate_suite(project, suite):
                for mode in ('Run', 'Debug'):
                    with self.subTest(case=case['name'], mode=mode):
                        run = asyncio.run(run_case(project, case, 'qa', {}, mode, 5))
                        self.assertEqual(check_case(case, run)['errors'], [])

    def test_reject_destination_conflicts_and_invalid_rules(self):
        with self.assertRaisesRegex(ValueError, 'conflict'):
            self.workbook_dispatch('Send to Kafka topic elsewhere.')
        with self.assertRaisesRegex(ValueError, 'Destinations row 3'):
            self.workbook_dispatch(address='=A2')
        with self.assertRaisesRegex(ValueError, 'fallback'):
            self.workbook_dispatch(rule='IFS(${lines.qty} > 3, 100, FALSE, 0)')
        with self.assertRaisesRegex(ValueError, 'fallback'):
            self.workbook_dispatch(rule='SWITCH(${lines.qty}, 1, 10)')

    def test_plain_english_ordered_batches(self):
        project = self.design('Publish each item in shipment.items in batches of 2 to '
                              'Kafka topic orders.out and GCP Pub/Sub topic audit.', [])
        pub = next(t for t in project.tasks if t.name == 'Publication')
        self.assertEqual(pub.groups[0].config['batchSize'], 2)
        self.assertEqual(len(pub.groups[0].member_activity_ids), 2)

    def test_recovery_resumes_incomplete_batch_and_confirms_only_after_success(self):
        project = self.design('Parse JSON. Publish each item in lines in batches of 2 to Kafka topic first '
                              'and GCP Pub/Sub topic second. Prevent duplicates by event.id for 3 days.')
        router = project.tasks[0]
        resources = {r.id: r for r in project.resources}
        sent = []

        async def run(data, fail=False):
            runtime = WorkflowRuntime()
            execute = runtime._execute_activity
            event = {'messages': [{'data': json.dumps(data)}],
                     'ackId': runtime.register_acknowledgement('kafka', 'fixture')}

            async def broker(a, ctx):
                if a.id == router.activities[0].id:
                    return event
                if a.type in ('pubsub', 'kafka'):
                    cfg = runtime.resolve_activity_config(a, ctx)
                    sent.append((cfg['topic'], cfg.get('data', cfg.get('message'))))
                    if fail and len(sent) == 4:
                        raise ValueError('Unavailable')
                    return {'sent': True}
                if a.type == 'confirm':
                    sent.append('confirm')
                return await execute(a, ctx)

            with patch.object(runtime, '_execute_activity', side_effect=broker):
                return (await runtime.run(router, event, resources=resources, project=project)).status

        data = {'event': {'id': 0}, 'lines': [1, 2, 3]}
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {'MINA_MESSAGE_STATE_FILE': td+'/test.db'}):
            self.assertEqual(asyncio.run(run(data, True)), 'failed')
            self.assertEqual(sent, [('first', [1, 2]), ('second', [1, 2]), ('first', [3]), ('second', [3])])
            sent.clear()
            self.assertEqual(asyncio.run(run({**data, 'lines': [4]})), 'failed')
            self.assertEqual(asyncio.run(run({'lines': [1]})), 'failed')
            self.assertEqual(sent, [])
            self.assertEqual(asyncio.run(run(data)), 'completed')
            self.assertEqual(sent, [('second', [3]), 'confirm'])
            sent.clear()
            self.assertEqual(asyncio.run(run(data)), 'completed')
            self.assertEqual(sent, ['confirm'])

    def test_debug_recovery_after_restarting_the_runtime(self):
        from app.debugger import DebugManager
        project = self.design('Parse JSON. Send to Kafka topic first and Kafka topic second. Prevent duplicates by orderId.')
        router = project.tasks[0]
        resources = {r.id: r for r in project.resources}
        for resource in resources.values():
            resource.config['mode'] = 'memory'

        async def exercise():
            for i, expected in enumerate((['first', 'second'], ['second'], [])):
                runtime = WorkflowRuntime()
                debug = DebugManager(runtime)
                session = debug.start(project, router.id, {}, resources, {}, [], pause_on_error=False)['sessionId']
                event = {'messages': [{'data': '{"orderId":"A"}'}],
                         'ackId': runtime.register_acknowledgement('kafka', 'fixture')}
                sent = []
                original = runtime.messaging

                async def broker(kind, cfg, ctx):
                    sent.append(cfg['topic'])
                    if i == 0 and len(sent) == 2:
                        raise ValueError('Unavailable')
                    return await original(kind, cfg, ctx)

                with patch.object(runtime, 'messaging', side_effect=broker):
                    view = await debug.trigger_event(session, event)
                    # A failed event job is reported, and the listener keeps
                    # waiting for the next event like a deployed listener.
                    self.assertEqual(view['status'], 'listening')
                    self.assertEqual(view['lastJobStatus'], 'failed' if i == 0 else None)
                    self.assertEqual(sent, expected)
                await debug.stop(session)

        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {'MINA_MESSAGE_STATE_FILE': td+'/test.db'}):
            asyncio.run(exercise())

    def test_recovery_claims_are_exclusive_fenced_and_expire(self):
        from app.delivery_recovery import _transition, MessageStateException
        from concurrent.futures import ThreadPoolExecutor
        from uuid import uuid4
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {'MINA_MESSAGE_STATE_FILE': td+'/test.db'}):
            for backend in ['sqlite'] + (['postgresql'] if os.getenv('MINA_QA_POSTGRES_DSN') else []):
                identity = (uuid4().hex, 'digest')
                def claim(owner):
                    try:
                        return _transition('claim', backend, identity, 0, str(owner), 86400)
                    except MessageStateException as exc:
                        self.assertIn('in progress', str(exc))
                        return False
                with patch.dict(os.environ, {'MINA_MESSAGE_STATE_POSTGRES_DSN': os.getenv('MINA_QA_POSTGRES_DSN', '')}):
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        results = list(pool.map(claim, range(8)))
                    self.assertEqual(sum(results), 1)
                    owner = str(results.index(True))
                    with self.assertRaises(MessageStateException):
                        _transition('complete', backend, identity, 0, 'stale', 86400)
                    _transition('renew', backend, identity, 0, owner, 86400)
                    _transition('complete', backend, identity, 0, owner, 86400)
                    self.assertFalse(claim('duplicate'))
                    if backend == 'sqlite':
                        with patch('app.delivery_recovery.time.time', return_value=4102444800):
                            self.assertTrue(claim('expired'))

    def test_key_required_for_recovery_and_retention_validated(self):
        for instruction in ('Prevent duplicates.', 'Deduplicate by id for 0 days.', 'Deduplicate by id for 366 days.',
                            'Prevent duplicates by event.id for one month.'):
            with self.subTest(instruction=instruction), self.assertRaises(ValueError):
                self.design('Send to Kafka topic out. ' + instruction)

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

    def test_fanout_publishes_transformation_not_previous_receipt(self):
        project = self.design('Send the transformed payload to Kafka topic orders.out, '
                              'GCP Pub/Sub topic audit and Kafka topic archive.', [])
        runtime = WorkflowRuntime()
        execute = runtime.execute
        router = project.tasks[0]
        event = {'messages': [{'data': json.dumps(self.source)}],
                 'ackId': runtime.register_acknowledgement('kafka', 'fixture')}
        sent = []

        async def capture(activity, ctx):
            if activity.id == router.activities[0].id:
                return event
            if activity.type in ('pubsub', 'kafka'):
                config = runtime.resolve_activity_config(activity, ctx)
                sent.append((config['topic'], config['message' if activity.type == 'kafka' else 'data']))
                return {'receipt': len(sent)}
            if activity.type == 'confirm':
                sent.append('confirm')
            return await execute(activity, ctx)

        with patch.object(runtime, 'execute', side_effect=capture):
            result = asyncio.run(runtime.run(router, event, resources={r.id: r for r in project.resources}, project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(sent, [('orders.out', self.target), ('audit', self.target), ('archive', self.target), 'confirm'])

    def test_same_broker_and_mixed_broker_fanout_cases(self):
        project = self.design('Parse JSON. Send to Kafka topic orders.out. Send to GCP Pub/Sub topic audit. '
                              'Send to Kafka topic archive. Retry publication twice.')
        pub = next(t for t in project.tasks if t.name == 'Publication')
        sends = pub.activities[1:-1]
        self.assertEqual([a.config['topic'] for a in sends], ['orders.out', 'audit', 'archive'])
        self.assertEqual(sends[0].config['resourceId'], sends[2].config['resourceId'])
        self.assertEqual([a.config['advanced']['retryCount'] for a in sends], [2]*3)
        for name in ('AI Router checks', 'AI Failure checks', 'AI Retry checks', 'AI Resilience Lab'):
            for case in validate_suite(project, project.test_suites[name]):
                for mode in ('Run', 'Debug'):
                    with self.subTest(suite=name, case=case['name'], mode=mode):
                        result = asyncio.run(run_case(project, case, 'qa', {}, mode, 5))
                        self.assertEqual(check_case(case, result)['errors'], [])

    def test_fanout_rejects_repeated_endpoints(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate publication destination'):
            self.design('Send to Kafka topic events and Kafka topic events.')
        with self.assertRaisesRegex(ValueError, 'complete name'):
            self.design('Send to Kafka topic events and Kafka topic orders/out.')

    def test_fanout_ignores_negations_and_fenced_examples(self):
        from app.ai_publication_route import extract_fanout
        for text in ('Never send to Kafka topic a and EMS queue b.',
                     '```\nSend to EMS queue a and EMS queue b.\n```'):
            self.assertEqual(extract_fanout(text), (text, []))
        project = self.design('Send to both EMS queue one and EMS topic two.')
        pub = next(t for t in project.tasks if t.name == 'Publication')
        self.assertEqual(pub.activities[1].config['queue'], 'one')
        self.assertEqual(pub.activities[2].config['topic'], 'two')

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
