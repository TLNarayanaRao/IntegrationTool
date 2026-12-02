import asyncio
from copy import deepcopy
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.ai_build_assets import attach_mapping, prepare_assets
from app.ai_build_stages import STAGES, apply_stages, compile_condition
from app.ai_builder import _review_proposal, local_proposal
from app.main import app
from app.models import Project, SchemaAsset
from app.runtime import WorkflowRuntime
from backend.tests.test_ai_build_assets import asset, workbook


class AIBuildStagesTests(unittest.TestCase):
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
        from app.raw_python import engine_python_files, raw_python_files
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
        for compiler in (engine_python_files, raw_python_files):
            result = parity.exported_result(compiler, exported, data, test_zip=True)
            self.assertEqual(result['body'], 'a7')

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
        self.assertEqual([task['name'] for task in response.json()['project']['tasks'][1:]], list(STAGES))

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
            return await WorkflowRuntime().run(project.tasks[0], json.dumps(payload), project=project)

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
                    stages = [tasks[item.config['taskId']] for item in draft.tasks[0].activities if item.type == 'call_task']
                    self.assertEqual([task.name for task in stages], list(STAGES))
                    self.assertEqual([item.type for item in stages[1].activities], ['start', 'end'])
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
            from app.raw_python import engine_python_files, raw_python_files
            from backend.tests.test_python_mapper_parity import PythonMapperParityTests
            exported = draft.model_dump()
            exported['tasks'][0]['id'] = exported['active_task_id'] = 'main'
            for task in exported['tasks']:
                for activity in task['activities']:
                    if activity['type'] == 'file':
                        activity['config']['overwrite'] = True  # The direct archive is exercised twice.
                        activity['config']['omitTimestamp'] = True
            for compiler in (engine_python_files, raw_python_files):
                parity = PythonMapperParityTests()
                stopped = parity.exported_result(compiler, exported, data)
                self.assertEqual(stopped['status'], 'filtered')
                self.assertFalse(path.exists())
                parity.exported_result(compiler, exported, {**data, 'status': 'OPEN'})
                self.assertEqual(json.loads(path.read_text()), {'id': 'ORD-7'})
                path.unlink()
