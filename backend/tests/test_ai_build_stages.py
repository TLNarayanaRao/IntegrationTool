import asyncio
from copy import deepcopy
import json
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.ai_build_assets import attach_mapping, prepare_assets
from app.ai_build_stages import apply_stages, compile_condition, inline_rules
from app.ai_builder import _review_proposal, local_proposal
from app.main import app
from app.models import Project, SchemaAsset
from app.runtime import WorkflowRuntime
from backend.tests.test_ai_build_assets import asset, workbook


class AIBuildStagesTests(unittest.TestCase):
    def test_case_colliding_task_ids_rejected_before_preview(self):
        proposal = local_proposal('Host POST /orders with a REST receiver and return JSON.', 'project')
        first = proposal['project']['tasks'][0]
        first['id'] = 'Order'
        proposal['project']['tasks'].append({**deepcopy(first), 'id':'order', 'name':'Other'})
        with self.assertRaisesRegex(ValueError, 'duplicate task identifiers'):
            _review_proposal(proposal)

    def test_filter_transaction_requires_unambiguous_paths_and_decisions(self):
        _, rules = inline_rules('If order_status is paid then process the request, otherwise filter the transaction.')
        self.assertEqual(rules[0][1], 'not (${input.request.order_status} = "paid")')
        with self.assertRaisesRegex(ValueError, 'must be opposites'):
            inline_rules('If status is paid then process the order and status is paid then filter the order.')
        source = asset('orders.json', b'{"Order":{"order_status":"paid"},"Previous":{"order_status":"pending"}}')
        with self.assertRaisesRegex(ValueError, 'ambiguous field order_status'):
            prepare_assets('Parse JSON.', [source], declared_rules=rules)
        _, qualified = inline_rules('If Order.order_status is not paid then filter the transaction.')
        design = prepare_assets('Parse JSON.', [source], declared_rules=qualified)
        self.assertEqual(design['stageRules']['Filters'][0][0], '${input.request.Order.order_status} != "paid"')

    def test_pubsub_order_filter_log_and_confirm_in_run_and_debug(self):
        from app.debugger import DebugManager
        requirement = ('Receive from GCP Pub/Sub subscriber. Parse JSON. '
                       'order_status is paid then process the request and order_status is not paid then filter the transaction. '
                       'Send to Kafka topic orders.out.')
        sample = {'Order': {'order_status': 'paid', 'order_id': '42', 'customer_id': 'C1'}}
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement,
                'design_assets': [asset('orders.json', json.dumps(sample).encode()).model_dump()]})
        self.assertEqual(response.status_code, 200, response.text)
        proposal = response.json()
        self.assertEqual(proposal['inferredRules'][0]['condition'], '${input.request.Order.order_status} != "paid"')
        project = Project.model_validate({'id': 'pubsub-order-filter', **proposal['project']})
        router = project.tasks[0]
        resources = {item.id: item for item in project.resources}

        async def verify():
            runtime = WorkflowRuntime()
            execute = runtime.execute
            actions = []

            async def observe(step, ctx):
                if step.type == 'kafka':
                    actions.append('published')
                    return {'published': True}
                if step.name == 'Log-Request':
                    actions.append(runtime.resolve_activity_config(step, ctx)['payload'])
                return await execute(step, ctx)

            with patch.object(runtime, 'execute', side_effect=observe):
                for debug in (False, True):
                    for status in ('paid', 'pending'):
                        actions.clear()
                        sample['Order']['order_status'] = status
                        handle = runtime.register_acknowledgement('pubsub', 'test', lambda: actions.append('confirmed'))
                        event = {'Data': json.dumps(sample), 'AckID': handle, 'ackId': handle}
                        if debug:
                            debugger = DebugManager(runtime)
                            session = debugger.start(project, router.id, {}, resources, {}, [])['sessionId']
                            try:
                                view = await debugger.trigger_event(session, event)
                                self.assertEqual(view['status'], 'listening', view.get('logs'))
                            finally:
                                await debugger.stop(session)
                        else:
                            result = await runtime.run(router, event, resources=resources, project=project,
                                                       entry_activity_id=router.activities[0].id, event_output=event)
                            self.assertEqual(result.status, 'completed', result.logs)
                        keys = {'Order.order_id': '42', 'Order.customer_id': 'C1'}
                        self.assertEqual(actions, (['published'] if status == 'paid' else []) + [keys, 'confirmed'])
        asyncio.run(verify())

    def test_plain_english_broker_names_and_generated_recovery_suite(self):
        requirement = ('Ingest orders from Kafka topic orders.in, parse JSON, then push the validated orders '
                       'to GCP Pub/Sub topic orders.out. Retry publication twice every 0 seconds.')
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
            self.assertEqual(response.status_code, 200, response.text)
            project = Project.model_validate({**response.json()['project'], 'id': 'ai-retry-test'})
            self.assertEqual(project.tasks[0].activities[0].config['topic'], 'orders.in')
            publication = next(task for task in project.tasks if task.name == 'Publication')
            publisher = next(item for item in publication.activities if item.type == 'pubsub')
            self.assertEqual(publisher.config['topic'], 'orders.out')
            self.assertEqual(publisher.config['advanced']['retryCount'], 2)
            with patch('app.main.get_project', return_value=project):
                report = client.post('/api/projects/ai-retry-test/mypyunit',
                                     json={'suite': project.test_suites['AI Router checks']}).json()
            self.assertTrue(report['passed'], report)
            self.assertEqual(len(report['results']), 4)
            for result in report['results'][2:]:
                attempts = [step['outcome'] for step in result['trace'] if step['activity'] == publisher.id]
                self.assertEqual(attempts, ['fault', 'success'])

    def test_generated_visual_mapping_uses_datacompose_without_design_files(self):
        requirement = 'Host POST /orders using an HTTP Listener. Parse JSON. Use Native Mapping.'
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
        self.assertEqual(response.status_code, 200, response.text)
        transformation = next(task for task in response.json()['project']['tasks'] if task['name'] == 'Transformation')
        self.assertEqual([activity['type'] for activity in transformation['activities']], ['start', 'mapper', 'end'])

    def test_acknowledgement_matches_source_protocol_in_generated_router(self):
        cases = [
            ('EMS topic subscriber', 'confirm', None),
            ('JMS queue receiver', 'confirm', None),
            ('Kafka receiver', 'confirm', None),
            ('GCP Pub/Sub subscriber', 'confirm', None),
            ('AMQP receive message', 'confirm', None),
            ('SQS receive message', 'basic', 'sqs_ack'),
            ('S3 bucket notification', 'basic', 'sqs_ack'),
            ('PostgreSQL CDC', 'basic', 'cdc_ack'),
        ]
        for source, kind, operation in cases:
            requirement = f'Source transport: {source}\nTarget transport: Kafka'
            with self.subTest(source=source):
                draft = apply_stages(local_proposal(requirement, 'project'), requirement)
                router = draft['project']['tasks'][0]
                entry, *_, ack, terminal = router['activities']
                self.assertEqual((ack['type'], ack['config'].get('operation'), terminal['type']), (kind, operation, 'end'))
                self.assertEqual(sum(step['id'] == ack['id'] for step in router['activities']), 1)
                for expression in ack['config']['inputMappings'].values():
                    self.assertIn(f'activities.{entry["id"]}.output.', expression)
                if entry['type'] == 'kafka':
                    self.assertFalse(entry['config']['enableAutoCommit'])
                publication = next(task for task in draft['project']['tasks'] if task['name'] == 'Publication')
                self.assertTrue(next(step['config']['waitForDelivery'] for step in publication['activities'] if step['type'] == 'kafka'))

    def test_generated_kafka_flow_releases_failed_delivery_for_retry(self):
        from app.debugger import DebugManager

        requirement = 'Receive the data from a Kafka topic. Parse JSON. Publish to Kafka.\nSource topic: source\nTarget topic: target'
        proposal = apply_stages(local_proposal(requirement, 'project'), requirement)
        project = Project.model_validate({'id': 'kafka-confirmation', **proposal['project']})
        router = project.tasks[0]
        receiver = router.activities[0]
        resources = {item.id: item for item in project.resources}
        for resource in resources.values():
            resource.config['mode'] = 'memory'

        async def exercise():
            runtime = WorkflowRuntime()
            context = {'resources': resources, 'last': {}, 'properties': {}, 'context': {}}
            await runtime.messaging('kafka', {**receiver.config, 'operation': 'publish', 'message': '{"id":7}'}, context)
            messaging = runtime.messaging

            async def unavailable(technology, config, context):
                if config['operation'] == 'publish':
                    self.assertTrue(config['waitForDelivery'])
                    self.assertEqual(len(runtime.acknowledgements), 1)
                    raise RuntimeError('broker rejected publish')
                return await messaging(technology, config, context)

            with patch.object(runtime, 'messaging', side_effect=unavailable):
                result = await runtime.run(router, {}, resources, project=project)
            self.assertEqual(result.status, 'failed')
            self.assertNotIn(router.activities[-2].id, result.activity_outputs)
            self.assertFalse(runtime.acknowledgements)
            event = await runtime.messaging('kafka', receiver.config, context)
            self.assertEqual(event['messages'][0]['data'], '{"id":7}')
            debugger = DebugManager(runtime)
            confirmation = router.activities[-2].id
            session = debugger.start(project, router.id, {}, resources, {}, [confirmation])['sessionId']
            view = await debugger.trigger_event(session, event)
            self.assertEqual((view['status'], view['currentActivityId']), ('paused', confirmation))
            self.assertEqual(len(runtime.acknowledgements), 1)
            view = await debugger.action(session, 'continue')
            self.assertEqual(view['status'], 'listening', view.get('logs'))
            self.assertFalse(runtime.acknowledgements)
            published = [message['data'] for key, messages in runtime.messages.items() if key.endswith(':target') for message in messages]
            self.assertEqual(published, [{'id': 7}])
            await debugger.stop(session)

        asyncio.run(exercise())

    def test_generated_sqs_acknowledges_the_receipt_after_publication(self):
        requirement = 'Listen on Amazon SQS and publish to Amazon S3.\nParse JSON.'
        proposal = apply_stages(local_proposal(requirement, 'project'), requirement)
        project = Project.model_validate({'id': 'sqs-confirmation', **proposal['project']})
        router = project.tasks[0]
        router.activities[0].config['queueUrl'] = 'test-inbox'
        router.activities[-2].config['queueUrl'] = 'test-inbox'
        for success in (True, False):
            with self.subTest(published=success):
                calls = []

                def backend(operation, cfg, payload):
                    calls.append(operation)
                    if operation == 'sqs_receive':
                        return {'received': True, 'body': '{"id":7}', 'receiptHandle': 'test-receipt'}
                    if operation == 's3_put':
                        if not success:
                            raise RuntimeError('synthetic upload failure')
                        self.assertEqual(payload, {'id': 7})
                        return {'etag': 'test'}
                    self.assertEqual(cfg['receiptHandle'], 'test-receipt')
                    self.assertEqual(cfg['queueUrl'], 'test-inbox')
                    return {'acknowledged': True}

                with patch('app.platform_connectors.execute', side_effect=backend):
                    result = asyncio.run(WorkflowRuntime().run(router, {}, project=project))
                self.assertEqual(result.status, 'completed' if success else 'failed')
                self.assertEqual(calls, ['sqs_receive', 's3_put', *(['sqs_ack'] if success else [])])

    def test_generated_ems_waits_for_jms_settlement_and_recovers_on_failure(self):
        requirement = 'Receive from an EMS queue. Parse JSON. Publish to Kafka.'
        design = apply_stages(local_proposal(requirement, 'project'), requirement)['project']
        project = Project.model_validate({'id': 'ems-confirmation', **design})
        router = project.tasks[0]
        router.activities[0].config['queue'] = 'orders'
        resources = {item.id: item for item in project.resources}
        resources[router.activities[0].config['resourceId']].config['serverUrl'] = 'tcp://broker.invalid:7222'
        for success in (True, False):
            with self.subTest(published=success):
                listener = Mock()
                listener.next_event = AsyncMock(side_effect=[
                    {'event': 'listening'},
                    {'event': 'message', 'body': '{"id":1}', 'deliveryId': 'test-delivery'},
                    {'event': 'settled', 'deliveryId': 'test-delivery'},
                ])
                runtime = WorkflowRuntime()
                messaging = runtime.messaging

                async def publish(technology, cfg, ctx):
                    if technology == 'kafka':
                        listener.acknowledge.assert_not_called()
                        if not success:
                            raise RuntimeError('synthetic publish failure')
                        return {'published': True}
                    return await messaging(technology, cfg, ctx)

                with patch('app.runtime.start_jms_listener', return_value=listener) as start, patch.object(runtime, 'messaging', side_effect=publish):
                    result = asyncio.run(runtime.run(router, {}, resources, project=project))
                self.assertTrue(start.call_args.args[2]['reportSettlement'])
                self.assertTrue(listener.receive_next.call_args.args[1]['confirmOnSuccess'])
                self.assertEqual(result.status, 'completed' if success else 'failed')
                listener.acknowledge.assert_called_once_with('test-delivery', success)
                self.assertEqual(listener.next_event.await_count, 3)
                self.assertFalse(runtime.acknowledgements)

    def test_generated_kafka_confirmation_runs_in_engine_python(self):
        from app.raw_python import engine_python_files

        requirement = 'Receive from Kafka. Parse JSON. Publish to Kafka.\nSource topic: source\nTarget topic: target'
        design = {'id': 'generated-kafka-ack', **apply_stages(local_proposal(requirement, 'project'), requirement)['project']}
        for resource in design['resources']:
            resource['config']['mode'] = 'memory'
        router = design['tasks'][0]
        task_id = router['id']
        receiver = router['activities'][0]['config']
        receiver.update(maxMessages=3, acknowledgeMode='Auto', enableAutoCommit=True)
        compiler = engine_python_files
        with self.subTest(format=compiler.__name__), TemporaryDirectory() as directory:
            for name, contents in compiler(design, {'local': []}).items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(contents)
            common = f"""
import asyncio
from application.main import run_task
"""
            seed = (f"""
from application.main import RUNTIME, prepare
async def main():
    project = prepare('local')
    resources = {{item.id: item for item in project.resources}}
    config = {{**{receiver!r}, 'operation': 'publish', 'message': '{{"id":7}}'}}
    await RUNTIME.messaging('kafka', config, {{'resources': resources, 'last': {{}}, 'context': {{}}}})
    await RUNTIME.messaging('kafka', {{**config, 'message': '{{"id":8}}'}}, {{'resources': resources, 'last': {{}}, 'context': {{}}}})
    await run_task({task_id!r})
    assert not RUNTIME.acknowledgements
    assert [message['data'] for key, messages in RUNTIME.messages.items() if key.endswith(':source') for message in messages] == ['{{"id":8}}']
    assert [message['data'] for key, messages in RUNTIME.messages.items() if key.endswith(':target') for message in messages] == [{{'id': 7}}]
""")
            check = subprocess.run([sys.executable, '-c', common + seed + '\nasyncio.run(main())'],
                                   cwd=directory, capture_output=True, text=True, timeout=30)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_kafka_json_with_xsd_reaches_every_start_and_pubsub_in_run_and_debug(self):
        from app.debugger import DebugManager
        from app.transformation import test_mapping

        xsd = b'''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="Order"><xs:complexType><xs:sequence>
            <xs:element name="orderId" type="xs:string"/>
          </xs:sequence></xs:complexType></xs:element></xs:schema>'''
        target = b'{"type":"object","properties":{"id":{"type":"string"}},"required":["id"]}'
        requirement = ('Receive the data from a Kafka topic. Parse JSON. Log. Send the data to GCP Pub/Sub.\n'
                       'Map field Order.orderId to id using uppercase.')
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            reply = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement,
                'design_assets': [asset('source.xsd', xsd).model_dump(), asset('target.json', target).model_dump()]})
        self.assertEqual(reply.status_code, 200, reply.text)
        project = Project.model_validate({'id': 'kafka-stage-payload', **reply.json()['project']})
        router = project.tasks[0]
        resources = {resource.id: resource for resource in project.resources}
        parsers = [step for task in project.tasks for step in task.activities if step.config.get('operation') == 'parse']
        self.assertEqual([(step.type, step.config.get('schemaType')) for step in parsers], [('json', 'XSD')])
        sample = {'orderId': 'ord-9'}
        mapper = next(step for task in project.tasks for step in task.activities if step.type == 'mapper')
        self.assertEqual(test_mapping(mapper.config, sample)['output'], {'id': 'ORD-9'})
        message = {'messages': [{'data': json.dumps(sample)}]}
        output = {'document': {'id': 'ORD-9'}}

        async def verify():
            runtime = WorkflowRuntime()
            execute = runtime.execute
            starts, published, attempts = {}, [], []
            def delivery():
                return {**message, 'ackId': runtime.register_acknowledgement(
                    'kafka', 'sample', lambda: attempts.append('confirmed'), lambda: attempts.append('released'))}
            event = delivery()

            async def with_publisher(step, ctx):
                if step.type == 'pubsub':
                    self.assertFalse(attempts)
                    self.assertTrue(step.config['waitForDelivery'])
                    published.append(runtime.resolve_activity_config(step, ctx)['data'])
                    return {'published': True}
                value = await execute(step, ctx)
                if step.type == 'start':
                    starts[step.id] = (ctx['input'], value)
                return value

            def assert_starts():
                self.assertEqual(len(starts), 6)
                for task in project.tasks[1:]:
                    entry = task.activities[0]
                    stage_input, emitted = starts[entry.id]
                    if task.name == 'Publication':
                        self.assertNotIn('request', stage_input)
                        self.assertNotIn('original', stage_input)
                        self.assertEqual(stage_input['value'], output['document'])
                        self.assertEqual(emitted, output['document'])
                    else:
                        self.assertEqual(stage_input['Order'], sample, task.name)
                        self.assertNotIn('request', stage_input)
                        self.assertNotIn('original', stage_input)
                        self.assertEqual(emitted['Order'], sample, task.name)
                    schema_id = entry.config['outputSchemaId']
                    linked = next(item for item in project.schemas if item.id == schema_id)
                    self.assertEqual(linked.name, 'target.json' if task.name == 'Publication' else 'source.xsd')
                self.assertEqual(published, [output['document']])
                self.assertEqual(attempts, ['confirmed'])

            with patch.object(runtime, 'execute', side_effect=with_publisher):
                result = await runtime.run(router, event, resources=resources, project=project,
                                           entry_activity_id=router.activities[0].id, event_output=event)
                self.assertEqual(result.status, 'completed', result.logs)
                assert_starts()
                starts.clear()
                published.clear()
                attempts.clear()
                event = delivery()
                debugger = DebugManager(runtime)
                session = debugger.start(project, router.id, {}, resources, {}, [])['sessionId']
                try:
                    view = await debugger.trigger_event(session, event)
                    self.assertEqual(view['status'], 'listening', view.get('logs'))
                    assert_starts()
                finally:
                    await debugger.stop(session)

        asyncio.run(verify())

    def test_plain_english_receive_data_and_send_data_create_messaging_flow(self):
        requirement = 'received the data from a kafka topic, send the data to gcp pubsub topic'
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            ai = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
            jira = client.post('/api/ai/jira/design', json={'scope': 'project', 'story': requirement, 'name': 'Kafka relay'})
            named = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement +
                                                         '\nSource topic: orders.in\nTarget topic: orders-out'})
        for reply in (ai, jira, named):
            self.assertEqual(reply.status_code, 200, reply.text)
            result = reply.json()
            router, *tasks = result['project']['tasks']
            receiver = router['activities'][0]
            publication = next(task for task in tasks if task['name'] == 'Publication')
            publisher = publication['activities'][1]
            self.assertEqual((router['name'], router['kind']), ('Router', 'starter'))
            self.assertEqual((receiver['type'], receiver['config']['operation']), ('kafka', 'receive'))
            self.assertEqual((publisher['type'], publisher['config']['operation']), ('pubsub', 'publish'))
            self.assertEqual(publisher['config']['inputMappings']['data'], '${input.value}')
            if reply is named:
                self.assertEqual(receiver['config']['topic'], 'orders.in')
                self.assertEqual(publisher['config']['topic'], 'orders-out')
            else:
                findings = {field for item in result['activityReview']['setup'] for field in item['fields']}
                self.assertIn('Kafka source topic', findings)
                self.assertIn('Pub/Sub target topic', findings)

    def test_both_project_builders_compile_inline_mappings_and_test_source_example(self):
        files = [asset('incoming.json', b'{"orderId":"ord-3","quantity":2}').model_dump(),
                 asset('outgoing.json', b'{"id":"SHAPE-EXAMPLE","units":1}').model_dump()]
        requirement = 'Map field orderId to id using uppercase.\nMap field quantity to units.'
        inputs = {'scope': 'project', 'design_assets': files[::-1], 'design_file_roles':
                  {'source_schema': 'incoming.json', 'target_schema': 'outgoing.json'}}
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            ai = client.post('/api/ai/generate', json={**inputs, 'requirement': requirement})
            inferred = client.post('/api/ai/generate', json={**inputs, 'requirement': requirement, 'design_file_roles': None})
            jira = client.post('/api/ai/jira/design', json={**inputs, 'story': requirement, 'name': 'Orders', 'issue_key': 'INT-7'})
            missing = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
            conflict = client.post('/api/ai/generate', json={**inputs, 'requirement': requirement + '\nMap field orderId to id.'})
        for reply in (ai, jira, inferred):
            self.assertEqual(reply.status_code, 200, reply.text)
            result = reply.json()
            sample = result['automaticSampleResult']
            self.assertEqual(sample['status'], 'passed', sample)
            self.assertEqual(sample['name'], 'incoming.json')
            self.assertEqual(json.loads(sample['output']), {'id': 'ORD-3', 'units': 2})
        self.assertEqual(ai.json()['planningDecisions'], jira.json()['planningDecisions'])
        self.assertEqual(ai.json()['activityReview'], jira.json()['activityReview'])
        self.assertIn('INT-7', jira.json()['project']['description'])
        self.assertEqual(missing.status_code, 422)
        self.assertIn('source and target contracts', missing.text)
        self.assertEqual(conflict.status_code, 422)
        self.assertIn('maps target id more than once', conflict.text)

    def test_existing_flow_review_and_insertion_share_the_same_design(self):
        flow = {'name': 'Orders', 'source': 'parse', 'target': 'end',
                'activities': [{'id': 'parse', 'name': 'Parse JSON', 'type': 'json', 'operation': 'parse'},
                               {'id': 'end', 'name': 'End', 'type': 'end'}],
                'transitions': [['parse', 'end', 'success']]}
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            for scope in ('analyze', 'task'):
                with self.subTest(scope=scope):
                    requirement = 'Publish to Kafka after the selected step.' if scope == 'task' else 'Parse JSON and publish to Kafka.'
                    options = {'scope': scope, 'flow': flow, 'name': 'Orders change'}
                    ai = client.post('/api/ai/flow', json={**options, 'requirement': requirement})
                    jira = client.post('/api/ai/jira/design', json={**options, 'story': requirement, 'issue_key': 'INT-7'})
                    self.assertEqual(ai.status_code, 200, ai.text)
                    self.assertEqual(jira.status_code, 200, jira.text)
                    self.assertEqual(ai.json()['summary'], jira.json()['summary'])
                    if scope == 'task':
                        steps = ai.json()['project']['tasks'][0]['activities']
                        self.assertEqual(steps, jira.json()['project']['tasks'][0]['activities'])
                        self.assertEqual([step['type'] for step in steps], ['kafka'])
                    else:
                        self.assertIsNone(ai.json()['project'])

    def test_every_catalog_starter_resolves_from_its_palette_label(self):
        from app.ai_activity_catalog import PALETTE
        from app.ai_build_transports import starter_operation, transport_intent

        for row in PALETTE:
            entry = row['type'], row['operation']
            if starter_operation(entry):
                with self.subTest(entry=entry):
                    source, _, unresolved = transport_intent(f'Host a {row["label"]}.')
                    self.assertEqual([step[:2] for step in source], [entry])
                    self.assertFalse(unresolved)

    def test_plain_english_selects_catalog_starter_and_publication_variants(self):
        cases = [
            ('Run every 5 minutes. Write to a file.', ('timer', 'schedule'), ('file', 'write')),
            ('Watch for incoming files. Upload to SFTP.', ('file', 'poll'), ('sftp', 'put')),
            ('Host an endpoint using SOAP. Invoke REST.', ('soap', 'service'), ('rest', 'invoke')),
            ('Listen on Amazon SQS and publish to Amazon S3.', ('basic', 'sqs_receive'), ('basic', 's3_put')),
            ('Trigger on S3 events. Send to RabbitMQ.', ('basic', 's3_event'), ('amqp', 'send')),
            ('Listen on PostgreSQL CDC. Send to JMS.', ('basic', 'cdc_receive'), ('jms', 'send_message')),
            ('Subscribe to an EMS topic and send to an EMS topic.', ('ems', 'topic_subscriber'), ('ems', 'publish')),
            ('Host an SAP RFC/BAPI listener. Invoke SOAP.', ('sap', 'rfc_bapi_listener'), ('soap', 'request_reply')),
        ]
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            for requirement, source, target in cases:
                with self.subTest(requirement=requirement):
                    response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
                    self.assertEqual(response.status_code, 200, response.text)
                    tasks = response.json()['project']['tasks']
                    router = tasks[0]
                    publication = next(task for task in tasks if task['name'] == 'Publication')
                    self.assertEqual(router['kind'], 'starter')
                    self.assertEqual((router['activities'][0]['type'], router['activities'][0]['config']['operation']), source)
                    self.assertEqual((publication['activities'][1]['type'], publication['activities'][1]['config']['operation']), target)
                    if source == ('timer', 'schedule'):
                        self.assertEqual(router['activities'][0]['config']['interval'], 5)
                    if target == ('soap', 'request_reply'):
                        self.assertEqual(publication['activities'][1]['config']['inputMappings']['envelope'], '${input.value}')

    def test_unknown_protocols_keep_editable_topology_and_block_runtime_exports(self):
        from app.ai_build_transports import transport_intent

        self.assertEqual(transport_intent('Receive events from acmebus; send the result to otherbridge.')[2],
                         {'source': 'acmebus', 'target': 'otherbridge'})
        specification = {'scope': 'project', 'requirement':
                         'Listen on AcmeBus. Parse JSON and transform. Send the result to OtherBridge.'}
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json=specification)
            self.assertEqual(response.status_code, 200, response.text)
            preview = response.json()
            project = Project.model_validate({'id': 'placeholder-test', **preview['project']})
            router = project.tasks[0]
            project.active_task_id = router.id
            publication = next(task for task in project.tasks if task.name == 'Publication')
            source, target = router.activities[0], publication.activities[1]
            self.assertEqual(router.kind, 'starter')
            self.assertEqual(source.config['aiTransportPlaceholder'], {'role': 'source', 'protocol': 'AcmeBus'})
            self.assertEqual(target.config['aiTransportPlaceholder'], {'role': 'target', 'protocol': 'OtherBridge'})
            self.assertEqual(preview['project']['resources'], [])
            setup = {item['activity']: item['fields'][0] for item in preview['activityReview']['setup']}
            self.assertIn('AcmeBus', setup[source.name])
            self.assertIn('OtherBridge', setup[target.name])
            with patch('app.main.get_project', return_value=project):
                prefix = f'/api/projects/{project.id}'
                for action in ('run', 'debug'):
                    blocked = client.post(f'{prefix}/{action}', json={'task_id': router.id})
                    self.assertEqual(blocked.status_code, 400, blocked.text)
                    self.assertIn('AcmeBus', blocked.text)
                for archive in ('mpkg', 'python-engine', 'python-direct'):
                    blocked = client.get(f'{prefix}/package', params={'archive': archive})
                    self.assertEqual(blocked.status_code, 400, blocked.text)
                    self.assertIn('AcmeBus', blocked.text)
                source.config.pop('aiTransportPlaceholder')
                blocked = client.post(f'{prefix}/run', json={'task_id': router.id})
                self.assertEqual(blocked.status_code, 400, blocked.text)
                self.assertIn('OtherBridge', blocked.text)
            ordinary = local_proposal('Read from a file. Parse JSON.', 'task')
            self.assertEqual(ordinary['project']['tasks'][0]['kind'], 'subtask')

    def test_request_reply_used_before_mapping_stays_in_transformation(self):
        requirement = 'Host an HTTP Listener. SOAP Request Reply then transform.'
        proposal = apply_stages(local_proposal(requirement, 'project'), requirement)
        transform = next(task for task in proposal['project']['tasks'] if task['name'] == 'Transformation')
        self.assertEqual([activity['type'] for activity in transform['activities']], ['start', 'soap', 'transform', 'end'])

    def test_requested_transports_generate_a_starter_and_publish_the_working_value(self):
        cases = [
            ('Source transport: Apache Kafka\nTarget transport: GCP Pub/Sub',
             ('kafka', 'receive'), ('pubsub', 'publish'), 'data'),
            ('Subscribe to Google Cloud Pub/Sub. Send to an EMS queue.',
             ('pubsub', 'subscribe'), ('ems', 'queue_sender'), 'message'),
            ('Use REST API as the source and Kafka as the target.', ('rest', 'receiver'), ('kafka', 'publish'), 'message'),
            ('Use an HTTP Listener for POST /orders. Call the REST API.',
             ('http_listener', 'listen'), ('rest', 'invoke'), 'body'),
            ('Receive messages from an EMS queue. Send the transformed request to HTTP.',
             ('ems', 'queue_receiver'), ('http', 'request'), 'body'),
        ]
        document = {'id': 7, 'body': {'business': 'value'}}
        text = json.dumps(document)
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            for requirement, source, target, field in cases:
                with self.subTest(source=source, target=target):
                    reply = client.post('/api/ai/generate', json={
                        'scope': 'project', 'requirement': requirement + '\nParse JSON and transform.',
                    })
                    self.assertEqual(reply.status_code, 200, reply.text)
                    project = Project.model_validate({'id': 'transport-flow', **reply.json()['project']})
                    router = project.tasks[0]
                    publisher = next(task for task in project.tasks if task.name == 'Publication').activities[1]
                    self.assertEqual((router.kind, router.activities[0].type, router.activities[0].config['operation']), ('starter', *source))
                    self.assertEqual((publisher.type, publisher.config['operation']), target)
                    self.assertEqual(publisher.config['inputMappings'][field], '${input.value}')
                    event = {'messages': [{'data': text}]} if source[0] == 'kafka' else (
                        {'Data': text} if source[0] == 'pubsub' else {'body': text})
                    runtime = WorkflowRuntime()
                    if router.activities[0].config.get('confirmOnSuccess'):
                        event['ackId'] = runtime.register_acknowledgement(source[0], 'fixture')
                        self.assertEqual(router.activities[-2].type, 'confirm')
                    execute = runtime.execute
                    captured = []

                    async def execute_with_connectors(activity, ctx):
                        if activity.id == router.activities[0].id:
                            return event
                        if activity.id == publisher.id:
                            self.assertNotIn('request',ctx['input'])
                            captured.append((ctx['input']['value'], runtime.resolve_activity_config(activity, ctx)[field]))
                            return {'receipt': True}
                        return await execute(activity, ctx)

                    with patch.object(runtime, 'execute', side_effect=execute_with_connectors):
                        resources = {item.id: item for item in project.resources}
                        result = asyncio.run(runtime.run(router, event, resources=resources, project=project))
                    self.assertEqual(result.status, 'completed', result.logs)
                    self.assertEqual(captured, [(document, document)])

    def test_installed_router_template_passes_parsed_and_transformed_payloads(self):
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests

        template = Path(__file__).resolve().parents[2] / 'frontend/public/samples/router-main-template.json'
        draft = json.loads(template.read_text(encoding='utf-8'))
        router = next(task for task in draft['tasks'] if task['id'] == 'router')
        main = next(task for task in draft['tasks'] if task['id'] == 'main')
        transform = next(task for task in draft['tasks'] if task['id'] == 'transformation')
        self.assertEqual([activity['type'] for activity in router['activities']], ['start', 'json', 'call_task', 'confirm', 'end'])
        self.assertEqual([activity['config']['taskId'] for activity in main['activities'] if activity['type'] == 'call_task'],
                         ['filters', 'validation', 'enrichment', 'transformation', 'publication'])
        transform['activities'][-1]['config']['inputMappings'] = {'result.transformed': '${input.request.order}'}
        # The archive helper enters task "main", so free that ID for Router.
        main['id'] = router['activities'][2]['config']['taskId'] = 'business-pipeline'
        router['id'] = draft['active_task_id'] = 'main'
        draft['tasks'] = [router, *(task for task in draft['tasks'] if task is not router)]
        draft.pop('process', None)
        source = {'order': 42}
        input_ = {'payload': json.dumps(source), 'transactionId': 'order-42'}
        expected = {'status': 'accepted', 'payload': {'transformed': 42}, 'transactionId': 'order-42'}
        project = Project.model_validate(draft)
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], input_, project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        for name in ('Filters', 'Validation', 'Enrichment', 'Transformation', 'Publication'):
            self.assertEqual(result.activity_outputs[f'Call-{name}']['input']['payload']['request'], source)
        self.assertEqual(result.activity_outputs['Call-Publication']['input']['payload']['payload'], {'transformed': 42})
        self.assertFalse(result.activity_outputs['Confirm-Message']['output']['confirmed'])
        parity = PythonMapperParityTests()
        parity.assert_studio(draft, input_, expected)
        parity.assert_exports(draft, input_, expected, test_zip=True)

    def test_activity_eligibility_matches_palette_and_drafts_each_applicable_operation(self):
        from app.ai_activity_catalog import ACTIVITIES, PALETTE, definition, eligibility
        from app.ai_builder import story_operations
        from app.models import ActivityKind
        from typing import get_args

        self.assertEqual(len(PALETTE), len(ACTIVITIES))
        self.assertTrue({kind for kind, _ in ACTIVITIES}.issubset(get_args(ActivityKind)))
        for row in PALETTE:
            kind, op, label = row['type'], row['operation'], row['label']
            with self.subTest(activity=label):
                phrase = 'Script Transform' if kind == 'script_transform' else label
                if kind not in ('start', 'end'):
                    matches = story_operations(phrase)
                    self.assertEqual(len(matches), 1, matches)
                    self.assertEqual(definition(*matches[0][:2]), row)
                if eligibility(row) == 'draftable':
                    draft = _review_proposal(local_proposal(f'Use {phrase}.', 'task'))
                    actual = [definition(item['type'], item['config']['operation'])
                              for item in draft['project']['tasks'][0]['activities']]
                    self.assertIn(row, actual)
                if eligibility(row) == 'manual':
                    with self.assertRaisesRegex(ValueError, 'supply your implementation'):
                        local_proposal(f'Use {label}.', 'task')

    def test_activity_review_uses_operation_and_connection_eligibility(self):
        requirement = ('AMQP Receive Message. Source queue: "incoming". Parse JSON. '
                       'Script Transform. Snowflake Insert. AS2 Send.')
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
        self.assertEqual(response.status_code, 200, response.text)
        proposal = response.json()
        self.assertEqual({item['type'] for item in proposal['project']['resources']}, {'amqp','snowflake','trading_partner'})
        review = proposal['activityReview']
        self.assertEqual(review['total'], review['draftable'] + review['contextual'] + review['manual'])
        self.assertTrue(any(item['activity'] == 'Snowflake-Insert' and item['task'] == 'Publication' for item in review['setup']))
        self.assertTrue(any(item['activity'] == 'Transform' and item['task'] == 'Transformation' for item in review['setup']))

        invalid = local_proposal('Read File.', 'task')
        invalid['project']['tasks'][0]['activities'][1]['config']['operation'] = 'read_imaginary_operation'
        with self.assertRaisesRegex(ValueError, 'unsupported AI Build operation'):
            _review_proposal(invalid, model_generated=True)
        dynamic = local_proposal('Assign. Variable: "flag".', 'task')
        dynamic['project']['tasks'][0]['activities'][1]['config']['inputMappings']['operation'] = '${input.operation}'
        with self.assertRaisesRegex(ValueError, 'choose a fixed operation'):
            _review_proposal(dynamic, model_generated=True)
        self.assertNotIn('delete', [item['config']['operation'] for item in local_proposal(
            'Use Read File without Delete File.', 'task')['project']['tasks'][0]['activities']])

    def test_cloudevent_flow_in_run_debug_and_engine_python(self):
        from app.raw_python import engine_python_files
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests

        requirement = ('Host POST /events using an HTTP Listener. Parse JSON. Create CloudEvent. '
                       'Event type: "order.received". Event source: "/orders". Event id: "order-7".')
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
        self.assertEqual(response.status_code, 200, response.text)
        exported = {'id': 'cloud-event-ai-build', **response.json()['project'], 'active_task_id': 'main'}
        exported['tasks'][0]['id'] = 'main'
        fixture = {'body': {'id': 7}}
        expected = {'__httpResponse': True, 'statusCode': 200, 'headers': {'content-type': 'application/cloudevents+json'}, 'body': {
            'specversion': '1.0', 'id': 'order-7', 'type': 'order.received', 'source': '/orders', 'data': {'id': 7},
        }}
        parity = PythonMapperParityTests()
        parity.assert_studio(exported, fixture, expected)
        compiler = engine_python_files
        result = parity.exported_result(compiler, exported, fixture, test_zip=True)
        self.assertEqual({key: result[key] for key in ('statusCode', 'headers', 'body')},
                         {key: expected[key] for key in ('statusCode', 'headers', 'body')})

    def test_plain_english_generates_three_rule_tests_and_executes_in_each_runtime(self):
        from app.raw_python import engine_python_files
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests

        requirement = ('Host POST /orders using an HTTP Listener. Parse JSON. '
                       'Skip orders when status is CANCELLED. Amount must be positive.')
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
        self.assertEqual(response.status_code, 200, response.text)
        proposal = response.json()
        self.assertEqual([rule['condition'] for rule in proposal['inferredRules']],
                         ['${input.request.status} = "CANCELLED"', 'not (${input.request.amount} > 0)'])
        tests = proposal['generatedRuleTests']
        self.assertEqual([(test['outcome'], test['status']) for test in tests],
                         [('accepted', 'passed'), ('filtered', 'passed'), ('validation-failed', 'passed')])
        self.assertFalse(proposal['ruleCoverageGaps'])
        exported = {'id': 'plain-english-rule-build', **proposal['project'], 'active_task_id': 'main'}
        exported['tasks'][0]['id'] = 'main'
        model = Project.model_validate(exported)
        resources = {item.id: item for item in model.resources}
        parity = PythonMapperParityTests()
        for test, status in zip(tests, (200, 204, 422)):
            request = json.loads(test['fixture'])['request']
            fixture = {'body': {**request, 'transactionId': 'rule-parity'}}
            result = asyncio.run(WorkflowRuntime().run(model.tasks[0], fixture, resources=resources, project=model))
            self.assertEqual(result.status, 'completed', result.logs)
            self.assertEqual(result.output['statusCode'], status)
            parity.assert_studio(exported, fixture, result.output)
            compiler = engine_python_files
            self.assertEqual(parity.exported_result(compiler, exported, fixture, test_zip=True)['statusCode'], status)

    def test_generated_coverage_does_not_claim_a_shadowed_validation_case(self):
        from app.ai_rule_inference import generate_policy_samples

        prompt, rules = inline_rules('Parse JSON. Skip records where amount is less than or equal to zero. '
                                     'Reject requests if amount is below zero. Require OAuth for HTTP Request.')
        self.assertIn('Require OAuth', prompt)
        self.assertEqual([rule[1] for rule in rules], ['${input.request.amount} <= 0', '${input.request.amount} < 0'])
        assets = prepare_assets(prompt, declared_rules=rules)
        generated, gaps = generate_policy_samples(assets['stageRules'])
        self.assertEqual([sample.expected_outcome for sample in generated], ['accepted', 'filtered'])
        self.assertEqual([gap['outcome'] for gap in gaps], ['validation-failed'])
        with self.assertRaisesRegex(ValueError, 'Requirement line 2.*enter a filter'):
            inline_rules('Parse JSON.\nFilter when:')

    def test_inline_rule_sample_previews_and_generated_http_outcomes(self):
        requirement = ('Host POST /orders using an HTTP Listener and Parse JSON.\n'
                       'Filter when: ${request.status} = "OLD => CANCELLED" => Skip cancelled orders\n'
                       'Reject when: ${request.amount} <= 0 => Amount must be positive')
        expected = [('filtered', 'OLD => CANCELLED', 0, 204), ('validation-failed', 'NEW', 0, 422), ('accepted', 'NEW', 10, 200)]
        samples = [{'name': f'{outcome}.json', 'expected_outcome': outcome,
                    'content': json.dumps({'request': {'status': status, 'amount': amount}})}
                   for outcome, status, amount, _ in expected]
        samples.append({**samples[0], 'name': 'wrong.json', 'expected_outcome': 'accepted'})
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement, 'samples': samples})
            self.assertEqual(response.status_code, 200, response.text)
            proposal = response.json()
            self.assertEqual([(row['status'], row['outcome']) for row in proposal['sampleResults']],
                             [('passed', outcome) for outcome, *_ in expected] + [('failed', 'filtered')])
            self.assertEqual(proposal['sampleResults'][0]['reason'], 'Skip cancelled orders')
            invalid = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement + '\nFilter when: nonsense'})
            self.assertEqual(invalid.status_code, 422)
            self.assertIn('Requirement line 4', invalid.json()['detail'])
            jira = client.post('/api/ai/jira/design', json={'scope': 'project', 'name': 'Orders', 'story': requirement})
            self.assertEqual(jira.status_code, 200, jira.text)

        async def verify(project):
            resources = {asset.id: asset for asset in project.resources}
            for _, status, amount, code in expected:
                result = await WorkflowRuntime().run(project.tasks[0], {'body': {'status': status, 'amount': amount}},
                                                     resources=resources, project=project)
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(result.output['statusCode'], code)

        for draft in (proposal['project'], jira.json()['project']):
            asyncio.run(verify(Project.model_validate({'id': 'inline-gates', **draft})))

        from app.raw_python import engine_python_files
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests
        exported = deepcopy(proposal['project'])
        exported.update(id='inline-gates', active_task_id='main')
        exported['tasks'][0]['id'] = 'main'
        parity = PythonMapperParityTests()
        fixture = {'body': {'status': 'OLD => CANCELLED', 'amount': 0}}
        parity.assert_studio(exported, fixture, {'__httpResponse': True, 'statusCode': 204, 'headers': {}, 'body': ''})
        compiler = engine_python_files
        self.assertEqual(parity.exported_result(compiler, exported, fixture, test_zip=True)['statusCode'], 204)

    def test_policy_sample_uses_fixture_instead_of_calling_enrichment(self):
        requirement = ('Parse JSON, then File write.\nEnrichment URL: "https://example.test/customers"\n'
                       'Reject when: ${enrichment.active} = false => Account blocked')
        execute = WorkflowRuntime.execute

        async def only_rules(runtime, activity, ctx):
            self.assertIn(activity.type, {'start', 'end', 'log', 'basic'})
            return await execute(runtime, activity, ctx)

        samples = [{'name': 'no-lookup.json', 'expected_outcome': 'validation-failed', 'content': '{"request":{}}'},
                   {'name': 'blocked.json', 'expected_outcome': 'validation-failed',
                    'content': '{"request":{},"enrichment":{"active":false}}'}]
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), patch.object(WorkflowRuntime, 'execute', only_rules), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement, 'samples': samples})
        self.assertEqual(response.status_code, 200, response.text)
        first, second = response.json()['sampleResults']
        self.assertEqual(first['status'], 'failed')
        self.assertIn('Supply enrichment', first['message'])
        self.assertEqual((second['status'], second['reason']), ('passed', 'Account blocked'))

    def test_lookup_dependent_validation_runs_after_enrichment(self):
        requirement = ('Parse JSON, then File write.\nEnrichment URL: "https://example.test/customers"\n'
                       'Reject when: ${enrichment.active} = false => Account blocked')
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
        self.assertEqual(response.status_code, 200, response.text)
        project = Project.model_validate({'id': 'lookup-dependent', **response.json()['project']})
        runtime = WorkflowRuntime()
        execute = runtime.execute
        lookups = []

        async def lookup(activity, ctx):
            if activity.type == 'http':
                lookups.append(ctx['input']['request'])
                return {'active': False}
            self.assertNotEqual(activity.type, 'file')
            return await execute(activity, ctx)

        with patch.object(runtime, 'execute', side_effect=lookup):
            result = asyncio.run(runtime.run(project.tasks[0], '{"id":"x"}', project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(lookups, [{'id': 'x'}])
        self.assertEqual((result.output['status'], result.output['reason']), ('validation-failed', 'Account blocked'))

    def test_inline_rules_precede_workbook_rules_and_check_closed_schema_fields(self):
        schema = json.dumps({'type': 'object', 'additionalProperties': False,
                             'properties': {'id': {'type': 'string'}}}).encode()
        book = Workbook()
        book.active.title = 'Filters'
        book.active.append(['Condition', 'Message'])
        book.active.append(['${request.id} = "one"', 'workbook'])
        binary = BytesIO()
        book.save(binary)
        files = [asset('source.json', schema), asset('target.json', schema), asset('filters.xlsx', binary.getvalue())]
        base = 'Source schema: "source.json"\nTarget schema: "target.json"'
        prompt, rules = inline_rules(base + '\nFilter when: ${request.id} = "one" => inline')
        prepared = prepare_assets(prompt, files, declared_rules=rules)
        self.assertEqual([reason for _, reason in prepared['stageRules']['Filters']], ['inline', 'workbook'])
        prompt, rules = inline_rules(base + '\nReject when: ${request.missing} = "one"')
        with self.assertRaisesRegex(ValueError, r'Requirement line 3 .*request field missing'):
            prepare_assets(prompt, files, declared_rules=rules)

    def test_project_review_checks_subtask_calls_and_resolves_names_to_ids(self):
        def task(id_, name, target=None):
            nodes = [{'id': 'Start', 'type': 'start', 'name': 'Start'}]
            if target is not None:
                nodes.append({'id': 'Call', 'type': 'call_task', 'name': 'Call', 'config': {'taskId': target}})
            nodes.append({'id': 'End', 'type': 'end', 'name': 'End'})
            return {'id': id_, 'name': name, 'package_path': 'Drafts', 'activities': nodes,
                    'transitions': [{'id': f'edge-{i}', 'source': left['id'], 'target': right['id']}
                                    for i, (left, right) in enumerate(zip(nodes, nodes[1:]))]}

        def proposal(*tasks):
            return {'provider': 'local-blueprint', 'scope': 'project', 'summary': 'Call graph',
                    'project': {'name': 'Call graph', 'tasks': list(tasks)}}

        with self.assertRaisesRegex(ValueError, 'cyclic subtask calls'):
            _review_proposal(proposal(task('main', 'Main'), task('a', 'A', 'b'), task('b', 'B', 'a')))
        with self.assertRaisesRegex(ValueError, 'Missing-Child'):
            _review_proposal(proposal(task('main', 'Main', 'Missing-Child')))
        computed = task('main', 'Main', 'helper')
        computed['activities'][1]['config']['inputMappings'] = {'dynamicTaskId': '${input.task}'}
        with self.assertRaisesRegex(ValueError, 'fixed generated subtask target'):
            _review_proposal(proposal(computed, task('helper', 'Child Task')))
        reviewed = _review_proposal(proposal(task('main', 'Main', 'Drafts/Child-Task'), task('helper', 'Child Task')))
        self.assertEqual(reviewed['project']['tasks'][0]['activities'][1]['config']['taskId'], 'helper')
        staged = apply_stages(reviewed, 'Run the child task.')
        self.assertEqual(len(staged['project']['tasks']), 8)

    def test_outbound_rest_does_not_replace_explicit_http_listener(self):
        text = ('Host POST /orders using an HTTP Listener. Parse JSON, then REST API Invoke.\n'
                'Target protocol: REST\nTarget URL: "https://example.test/submit"')
        project = local_proposal(text, 'project')['project']
        self.assertEqual(project['tasks'][0]['activities'][0]['type'], 'http_listener')
        self.assertEqual(project['tasks'][0]['activities'][0]['config']['path'], '/orders')
        self.assertIn('invoke', [item['config']['operation'] for item in project['tasks'][0]['activities']])

    def test_explicit_mapping_sheet_cannot_fall_back_to_automatic_matches(self):
        schema = json.dumps({'type': 'object', 'properties': {'id': {'type': 'string'}}}).encode()
        book = Workbook()
        book.active.title = 'Filters'
        book.active.append(['Condition'])
        book.active.append(['${request.id} = "ignore"'])
        binary = BytesIO()
        book.save(binary)
        requirement = 'Source schema: "source.json". Target schema: "target.json". Mapping sheet: "RequiredMap".'
        with self.assertRaisesRegex(ValueError, 'RequiredMap'):
            prepare_assets(requirement, [asset('source.json', schema), asset('target.json', schema),
                                         asset('filters.xlsx', binary.getvalue())])
        with self.assertRaisesRegex(ValueError, 'source.json is invalid JSON at line 1, column'):
            prepare_assets(requirement, [asset('source.json', b'{"type":'), asset('target.json', schema)])

    def test_condition_rejects_unsupported_expression(self):
        for condition in ('unsupported(${request.id})', '${request.id} = "x" or ${request.id} >',
                          '${request.id} = "x" and (true false)', 'true or "${request.id}"'):
            with self.subTest(condition=condition), self.assertRaisesRegex(ValueError, 'Filters row 2'):
                compile_condition(condition, 'Filters row 2')
        self.assertEqual(compile_condition('${request.id} = "and" and not (${enrichment.valid} = false)', 'Filters row 2'),
                         '${input.request.id} = "and" and not (${input.enrichment.valid} = false)')
        self.assertEqual(compile_condition('(${request.id}="a")OR(${request.id}="b")', 'Filters row 2'),
                         '(${input.request.id} = "a") OR (${input.request.id} = "b")')

    def test_qualified_schema_paths_and_closed_request_rule_fields(self):
        source = SchemaAsset(id='in', name='order.json', source_path='incoming/order.json', content=json.dumps({
            'type': 'object', 'additionalProperties': False,
            'properties': {'id': {'type': 'string'}, 'items': {'type': 'array', 'items': {
                'type': 'object', 'additionalProperties': False, 'properties': {'name': {'type': 'string'}}}}},
        }))
        target = SchemaAsset(id='out', name='order.json', source_path='outgoing/order.json', content=json.dumps({
            'type': 'object', 'properties': {'orderId': {'type': 'string'}},
        }))
        requirement = 'Source schema: "incoming/order.json"\nTarget schema: "outgoing/order.json"'

        def compile_assets(path):
            book = Workbook()
            book.active.append(['Source Field', 'Target Field'])
            book.active.append(['id', 'orderId'])
            filters = book.create_sheet('Filters')
            filters.append(['Condition'])
            filters.append([f'${{request.{path}}} = "${{request.literal}}"'])
            content = BytesIO()
            book.save(content)
            return prepare_assets(requirement, [asset('maps.xlsx', content.getvalue())], [source, target])

        assets = compile_assets('items.0.name')
        self.assertEqual([item['source_path'] for item in assets['contracts']], [source.source_path, target.source_path])
        self.assertEqual(assets['rules'][0]['target'], 'orderId')
        with self.assertRaisesRegex(ValueError, r'maps\.xlsx: Filters row 2: request field items\.0\.typo'):
            compile_assets('items.0.typo')
        with self.assertRaisesRegex(ValueError, 'more than one workspace schema'):
            prepare_assets(requirement.replace('incoming/order.json', 'order.json'), (), [source, target])

    def test_attached_schema_mapping_is_inserted_before_http_response(self):
        requirement = 'Host POST /orders using an HTTP Listener.'
        schema = json.dumps({'type': 'object', 'properties': {'id': {'type': 'string'}}}).encode()
        path_refs = '\nSource schema: "source.json"\nTarget schema: "target.json"'
        assets = prepare_assets(requirement + path_refs, [asset('source.json', schema), asset('target.json', schema),
                                                          asset('rules.xlsx', workbook('id', 'id', 'Uppercase'))])
        proposal = local_proposal(requirement, 'project')
        checked = _review_proposal(attach_mapping(proposal, assets))
        second_entry = deepcopy(checked['project']['tasks'][0])
        second_entry['id'] = 'independent'
        draft = apply_stages(deepcopy(checked), requirement, assets)
        project = Project.model_validate({'id': 'http-schema-build', **draft['project']})
        resources = {item.id: item for item in project.resources}
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {'body': '{"id":"a7"}'}, resources=resources, project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['body'], {'id': 'A7'})
        target = next(schema for schema in project.schemas if schema.name == 'target.json')
        target.content = json.dumps({'type': 'object', 'properties': {'id': {'type': 'integer'}}, 'required': ['id']})
        updated = asyncio.run(WorkflowRuntime().run(project.tasks[0], {'body': '{"id":"a7"}'}, resources=resources, project=project))
        self.assertEqual(updated.status, 'failed')
        self.assertIn('id: expected integer', str(updated.logs))
        checked['project']['tasks'].append(second_entry)
        with self.assertRaisesRegex(ValueError, 'design files applies to one entry flow'):
            apply_stages(checked, requirement, assets)

    def test_cross_stage_variables_survive_in_run_and_python_archives(self):
        from app.raw_python import engine_python_files
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests

        requirement = 'Host POST /orders using an HTTP Listener. Parse JSON, then log.'
        proposal = local_proposal(requirement, 'project')
        _, parser, log, terminal = proposal['project']['tasks'][0]['activities']
        parser['config']['outputName'] = 'order'
        log['config']['inputMappings'] = {'message': '${vars.order.id}'}
        terminal['config']['inputMappings']['body'] = '${vars.order.id}'
        draft = apply_stages(proposal, requirement)
        project = Project.model_validate({'id': 'variable-scope', **draft['project']})
        resources = {item.id: item for item in project.resources}
        data = {'body': '{"id":"a7"}'}
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], data, resources=resources, project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual(result.output['body'], 'a7')
        self.assertTrue(any(item['message'] == 'a7' for item in result.logs))
        router = next(task for task in project.tasks if task.name == 'Router')
        self.assertEqual(router.activities[2].config['inputMappings']['message'], '${activities.Parse-JSON.output.id}')
        exported = project.model_dump()
        exported['tasks'][0]['id'] = exported['active_task_id'] = 'main'
        parity = PythonMapperParityTests()
        parity.assert_studio(exported, data, result.output)
        compiler = engine_python_files
        result = parity.exported_result(compiler, exported, data, test_zip=True)
        self.assertEqual(result['body'], 'a7')

    def test_bracket_indexed_references_survive_router_boundaries(self):
        from app.raw_python import engine_python_files
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests

        requirement = 'Parse JSON, then log.'
        proposal = local_proposal(requirement, 'project')
        _, parser, log, terminal = proposal['project']['tasks'][0]['activities']
        parser['config']['inputMappings'] = {'jsonString': '${input[1]}'}
        parser['config']['outputName'] = 'orders'
        log['config']['inputMappings'] = {'message': '${vars.orders[1].id}'}
        terminal['config']['inputMappings'] = {'selected': '${last[1].id}', 'other': '${last[2].id}'}
        draft = apply_stages(proposal, requirement)
        exported = {'id': 'indexed-router', **draft['project'], 'active_task_id': 'main'}
        exported['tasks'][0]['id'] = 'main'
        data = ['[{"id":"first"},{"id":"second"}]']
        project = Project.model_validate(exported)
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], data, project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        expected = {'selected': 'first', 'other': 'second'}
        self.assertEqual(result.output, expected)
        self.assertTrue(any(item['message'] == 'first' for item in result.logs))
        parity = PythonMapperParityTests()
        parity.assert_studio(exported, data, expected)
        compiler = engine_python_files
        self.assertEqual(parity.exported_result(compiler, exported, data, test_zip=True), expected)

    def test_model_retries_when_staging_rejects_a_connected_design(self):
        requirement = 'Parse JSON, then transform.'
        design = local_proposal(requirement, 'project')
        invalid = deepcopy(design)
        invalid['project']['tasks'][0]['transitions'][0].update(type='success_condition', condition='true()')
        requests = []
        client_type = httpx.AsyncClient

        def provider(request):
            requests.append(json.loads(request.content))
            reply = invalid if len(requests) == 1 else design
            return httpx.Response(200, json={'output': [{'content': [{'type': 'output_text', 'text': json.dumps(reply)}]}]})

        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fixture'}), patch('app.ai_builder.httpx.AsyncClient',
                side_effect=lambda **kwargs: client_type(transport=httpx.MockTransport(provider), **kwargs)), TestClient(app) as client:
            response = client.post('/api/ai/generate', json={'scope': 'project', 'requirement': requirement})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(requests), 2)
        self.assertEqual([task['name'] for task in response.json()['project']['tasks']],
                         ['Router', 'Main', 'Filters', 'Validation', 'Enrichment', 'Transformation', 'Publication'])

    def test_rules_require_parsed_transport_data_and_existing_enrichment(self):
        cases = [
            ('EMS receiver then send to Kafka.', '${request.orderId} = "low"', 'structured request fields'),
            ('Parse JSON then File write.', '${enrichment.eligible} = false', 'reads enrichment fields'),
        ]
        for requirement, expression, diagnostic in cases:
            rule = compile_condition(expression, 'Filters row 2')
            with self.subTest(expression=expression), self.assertRaisesRegex(ValueError, diagnostic):
                apply_stages(local_proposal(requirement, 'project'), requirement, {'stageRules': {'Filters': [(rule, '')]}})

    def test_named_mapping_sheet_can_be_combined_with_a_rules_only_workbook(self):
        schema = json.dumps({'type': 'object', 'properties': {'id': {'type': 'string'}}}).encode()
        book = Workbook()
        book.active.title = 'Filters'
        book.active.append(['Condition'])
        book.active.append(['${request.id} = "ignored"'])
        binary = BytesIO()
        book.save(binary)
        assets = prepare_assets('Source schema: "source.json". Target schema: "target.json". Mapping sheet: "Sheet".', [
            asset('filters.xlsx', binary.getvalue()), asset('source.json', schema), asset('target.json', schema),
            asset('mapping.xlsx', workbook('id', 'id')),
        ])
        self.assertEqual(assets['workbookRows'], 1)
        self.assertEqual(assets['stageRules']['Filters'], [('${input.request.id} = "ignored"', '')])

    def test_lookup_and_delivery_receipts_do_not_replace_publication_document(self):
        schema = json.dumps({'type': 'object', 'properties': {'id': {'type': 'string'}}}).encode()
        base = ('Parse JSON, then JDBC Query. Enrichment URL: "https://example.test/lookup". '
                'File write, log, then publish to Kafka. Target topic: "orders".')
        settings = 'Source schema: "source.json". Target schema: "target.json".'
        assets = prepare_assets(settings, [asset('source.json', schema), asset('target.json', schema),
                                           asset('mapping.xlsx', workbook('id', 'id', 'Uppercase'))])
        for requirement, mapped in ((base, None), (base + ' ' + settings, assets)):
            with self.subTest(mapped=bool(mapped)):
                plan = local_proposal(requirement, 'project')
                draft = apply_stages(attach_mapping(plan, mapped) if mapped else plan, requirement, mapped)
                project = Project.model_validate({'id': 'lookup-publication', **draft['project']})
                writes = []
                runtime = WorkflowRuntime()
                execute = runtime.execute

                async def capture(activity, ctx):
                    if activity.type in ('jdbc', 'http'):
                        return {'rows': [{'lookup': True}]}
                    if activity.type in ('file', 'kafka'):
                        config = runtime.resolve_activity_config(activity, ctx)
                        writes.append(config['textContent' if activity.type == 'file' else 'message'])
                        return {'receipt': True}
                    return await execute(activity, ctx)

                with patch.object(runtime, 'execute', side_effect=capture):
                    result = asyncio.run(runtime.run(project.tasks[0], {'id': 'a7'}, project=project))
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(writes, [{'id': 'A7' if mapped else 'a7'}] * 2)

    def test_staged_http_response_preserves_its_configured_body(self):
        requirement = 'Host POST /orders with a REST receiver.'
        proposal = local_proposal(requirement, 'project')
        terminal = proposal['project']['tasks'][0]['activities'][-1]
        terminal['config'].pop('inputMappings')
        terminal['config'].update(body='Accepted', contentType='text/plain')
        draft = apply_stages(proposal, requirement)
        project = Project.model_validate({'id': 'configured-response', **draft['project']})
        resources = {item.id: item for item in project.resources}
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {'body': {'id': 'a7'}}, resources=resources, project=project))
        self.assertEqual(result.status, 'completed', result.logs)
        self.assertEqual((result.output['body'], result.output['headers']['content-type']), ('Accepted', 'text/plain'))

    def test_both_builders_compile_and_execute_workbook_stages(self):
        source = {'type': 'object', 'properties': {name: {'type': kind} for name, kind in
                  [('orderId', 'string'), ('transactionId', 'string'), ('status', 'string'), ('amount', 'number')]}}
        target = {'type': 'object', 'properties': {'id': {'type': 'string'}}}
        book = Workbook()
        book.active.title = 'Mappings'
        book.active.append(['Source Field', 'Target Field', 'Transformation'])
        book.active.append(['orderId', 'id', 'Uppercase'])
        book.create_sheet('Filters').append(['Condition', 'Message'])
        book['Filters'].append(['${request.status} = "CANCELLED"', 'Cancelled order'])
        book['Filters'].append(['${request.status} = "DUPLICATE"', 'Duplicate order'])
        book.create_sheet('Validations').append(['Condition', 'Message'])
        book['Validations'].append(['${request.amount} <= 0', 'Amount must be positive'])
        content = BytesIO()
        book.save(content)
        files = [asset('source.json', json.dumps(source).encode()).model_dump(),
                 asset('target.json', json.dumps(target).encode()).model_dump(),
                 asset('rules.xlsx', content.getvalue()).model_dump()]
        story = ('Parse JSON, transform, then write to a file.\nSource schema: "source.json"\nTarget schema: "target.json"\n'
                 'Use workbook "rules.xlsx".\nBusiness keys: orderId\nTransaction ID: transactionId')

        async def run(project, payload):
            result = await WorkflowRuntime().run(project.tasks[0], json.dumps(payload), project=project)
            parses = [entry for entry in result.logs if entry.get('activityType') == 'json' and
                      entry.get('operation') == 'parse' and 'durationMs' in entry]
            self.assertEqual(len(parses), 1, result.logs)
            return result

        with TemporaryDirectory() as output_dir, patch.dict('os.environ', {'OPENAI_API_KEY': ''}):
            path = Path(output_dir) / 'orders.json'
            story += f'\nTarget path: "{path}"'
            with TestClient(app) as client:
                for route in ('/api/ai/generate', '/api/ai/jira/design'):
                    payload = {'requirement': story} if route.endswith('generate') else {'story': story, 'name': 'Orders'}
                    response = client.post(route, json={**payload, 'scope': 'project', 'design_assets': files})
                    self.assertEqual(response.status_code, 200, response.text)
                    draft = Project.model_validate({**response.json()['project'], 'id': 'stages-test'})
                    self.assertEqual(len(draft.tasks), 7)
                    tasks = {task.id: task for task in draft.tasks}
                    router = draft.tasks[0]
                    main_call, = [item for item in router.activities if item.type == 'call_task']
                    main = tasks[main_call.config['taskId']]
                    self.assertEqual((router.name, main.name), ('Router', 'Main'))
                    stages = [tasks[item.config['taskId']] for item in main.activities if item.type == 'call_task']
                    self.assertEqual([task.name for task in stages], ['Filters', 'Validation', 'Enrichment', 'Transformation', 'Publication'])
                    self.assertEqual([stage.name for stage in [router, *stages] for item in stage.activities
                                      if item.type == 'json' and item.config.get('operation') == 'parse'], ['Router'])
                    self.assertEqual([item.type for item in stages[2].activities], ['start', 'end'])
                    self.assertIn('file', [item.type for item in stages[-1].activities])
                    data = {'orderId': 'ord-7', 'transactionId': 'tx-1', 'status': 'DUPLICATE', 'amount': 10}
                    for changes, expected, reason in [({}, 'filtered', 'Duplicate order'),
                                                       ({'status': 'OPEN', 'amount': 0}, 'validation-failed', 'Amount must be positive')]:
                        result = asyncio.run(run(draft, {**data, **changes}))
                        self.assertEqual(result.status, 'completed', result.logs)
                        self.assertEqual((result.output['status'], result.output['transactionId'], result.output['reason']),
                                         (expected, 'tx-1', reason))
                        self.assertFalse(path.exists())
                        self.assertTrue(any(reason in entry['message'] and 'tx-1' in entry['message'] for entry in result.logs))
                    result = asyncio.run(run(draft, {**data, 'status': 'OPEN', 'transactionId': ''}))
                    self.assertEqual(result.status, 'completed', result.logs)
                    self.assertEqual(json.loads(path.read_text()), {'id': 'ORD-7'})
                    request_log = next(entry for entry in result.logs if entry['message'].startswith('Received request.'))
                    self.assertRegex(request_log['message'], r'transactionId=[a-f0-9-]{36}$')
                    self.assertEqual(request_log['payload'], {'orderId': 'ord-7'})
                    path.unlink()
            from app.raw_python import engine_python_files
            from backend.tests.test_python_mapper_parity import PythonMapperParityTests
            exported = draft.model_dump()
            exported['tasks'][0]['id'] = exported['active_task_id'] = 'main'
            for task in exported['tasks']:
                for activity in task['activities']:
                    if activity['type'] == 'file':
                        activity['config']['overwrite'] = True  # The direct archive is exercised twice.
                        activity['config']['omitTimestamp'] = True
            compiler = engine_python_files
            parity = PythonMapperParityTests()
            stopped = parity.exported_result(compiler, exported, data)
            self.assertEqual(stopped['status'], 'filtered')
            self.assertFalse(path.exists())
            parity.exported_result(compiler, exported, {**data, 'status': 'OPEN'})
            self.assertEqual(json.loads(path.read_text()), {'id': 'ORD-7'})
            path.unlink()
