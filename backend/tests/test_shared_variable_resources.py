import asyncio
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from app.debugger import DebugManager
from app.models import Project
from app.raw_python import engine_python_files, raw_python_files
from app.runtime import WorkflowRuntime


def shared_variable_project():
    schemas = [
        {'id': 'multi', 'name': 'orders.xsd', 'content': '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="other" type="xs:string"/><xs:element name="order" type="xs:integer"/>
        </xs:schema>'''},
        {'id': 'xml-sample', 'name': 'notice.xml', 'sample': True, 'content': '<notice><message>Ready</message></notice>'},
        {'id': 'json-sample', 'name': 'order.json', 'sample': True, 'content': '{"quantity":1}'},
    ]
    shared = [
        {'name': 'counter', 'scope': 'job', 'value': 1, 'data_type': 'integer'},
        {'name': 'counter', 'scope': 'application', 'value': 10, 'data_type': 'integer'},
        {'name': 'orderXml', 'scope': 'job', 'value': '<order>4</order>', 'data_type': 'string', 'schema_id': 'multi', 'schema_root': 'order'},
        {'name': 'noticeXml', 'scope': 'job', 'value': '<notice><message>Ready</message></notice>', 'data_type': 'string', 'schema_id': 'xml-sample'},
        {'name': 'orderJson', 'scope': 'job', 'value': {'quantity': 1}, 'data_type': 'object', 'schema_id': 'json-sample'},
    ]

    def basic(activity_id, operation, **config):
        return {'id': activity_id, 'name': activity_id, 'type': 'basic', 'config': {'operation': operation, **config}}

    activities = [
        {'id': 'Start', 'name': 'Start', 'type': 'start'},
        basic('Read-Job', 'get_shared_variable', name='counter', scope='job'),
        basic('Read-App', 'get_shared_variable', name='counter'),
        basic('Set-App', 'set_shared_variable', name='counter', inputMappings={'value': '${input.counter}'}),
        basic('Read-XML', 'get_shared_variable', name='noticeXml', scope='job'),
        basic('Read-JSON', 'get_shared_variable', name='orderJson', scope='job'),
        basic('Set-Order', 'set_shared_variable', name='orderXml', scope='job', inputMappings={'value': '${input.order}'}),
        basic('Read-Order', 'get_shared_variable', name='orderXml', scope='job'),
        {'id': 'End', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {
            'job': '${Read-Job.value}', 'application': '${Read-App.value}', 'xml': '${Read-XML.value}',
            'json': '${Read-JSON.value}', 'order': '${Read-Order.value}',
            'fault': 'coalesce(${context.error.message}, "none")',
        }}},
    ]
    transitions = [{'id': f'e{i}', 'source': a['id'], 'target': b['id']} for i, (a, b) in enumerate(zip(activities, activities[1:]))]
    transitions.append({'id': 'rejected', 'source': 'Set-Order', 'target': 'Read-Order', 'type': 'error'})
    return {'id': 'declared-variables', 'name': 'Declared-Variables', 'resources': [], 'schemas': schemas,
            'shared_variables': shared, 'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'subtask',
                                                 'activities': activities, 'transitions': transitions}]}


INPUTS = [{'counter': 20, 'order': '<order>7</order>'}, {'counter': 30, 'order': '<other>wrong root</other>'}]


def resource_bound_project():
    project = shared_variable_project()
    project['shared_variables'][1]['id'] = 'shared-counter'
    for activity in project['tasks'][0]['activities']:
        if activity['id'] in ('Read-App', 'Set-App'):
            activity['config'].update(sharedVariableId='shared-counter', name='old-name', scope='job')
    return project


class SharedVariableResourcesTests(unittest.TestCase):
    def assert_results(self, results):
        common = {'job': 1, 'xml': '<notice><message>Ready</message></notice>', 'json': {'quantity': 1}}
        self.assertEqual(results[0], {**common, 'application': 10, 'order': '<order>7</order>', 'fault': 'none'})
        second = results[1].copy()
        self.assertIn('Expected selected XSD root', second.pop('fault'))
        self.assertEqual(second, {**common, 'application': 20, 'order': '<order>4</order>'})

    def test_run_and_debug_use_the_declared_initial_values_and_reject_a_wrong_root(self):
        async def drive():
            project = Project.model_validate(resource_bound_project())
            for debug in (False, True):
                runtime = WorkflowRuntime()
                manager = DebugManager(runtime)
                results = []
                for data in INPUTS:
                    if debug:
                        started = manager.start(project, 'main', data, {}, {}, [], pause_on_error=False)
                        self.assertEqual(started['sharedVariables']['job']['counter'], 1)
                        result = await manager.action(started['sessionId'], 'continue')
                    else:
                        result = (await runtime.run(project.tasks[0], data, project=project)).model_dump()
                    self.assertEqual(result['status'], 'completed', result['logs'])
                    results.append(result['output'])
                self.assert_results(results)
        asyncio.run(drive())

    def test_scope_changes_follow_the_resource_id(self):
        async def drive():
            fixture = resource_bound_project()
            variable = fixture['shared_variables'][1]
            variable.update(scope='job', name='renamed_counter')
            project = Project.model_validate(fixture)
            runtime = WorkflowRuntime()
            for data in INPUTS:
                result = await runtime.run(project.tasks[0], data, project=project)
                self.assertEqual(result.status, 'completed', result.logs)
                self.assertEqual(result.activity_outputs['Read-App']['output'], {'name': 'renamed_counter', 'value': 10})
                self.assertEqual(result.activity_outputs['Set-App']['output']['value'], data['counter'])
        asyncio.run(drive())

    def test_missing_resource_does_not_fall_back_to_another_name(self):
        async def drive():
            project = Project.model_validate(resource_bound_project())
            project.shared_variables.pop(1)
            result = await WorkflowRuntime().run(project.tasks[0], INPUTS[0], project=project)
            self.assertEqual(result.status, 'failed')
            self.assertIn('Shared Variable resource "shared-counter" was not found', result.logs[-2]['message'])
        asyncio.run(drive())

    def test_updated_application_declaration_resets_only_its_own_value(self):
        async def drive():
            fixture = resource_bound_project()
            fixture['shared_variables'].append(dict(id='kept', name='kept', scope='application', value='initial'))
            old = Project.model_validate(fixture)
            runtime = WorkflowRuntime()
            before = await runtime.run(old.tasks[0], INPUTS[0], project=old)
            self.assertEqual(before.status, 'completed', before.logs)
            variables = runtime.shared_variables
            old_state = variables.bind_application(old.id)
            application = (old.id, 'local', None)
            variables.access('set_shared_variable', {'sharedVariableId': 'kept', 'value': 'retained'},
                             None, application=application, job={}, application_state=old_state,
                             declarations=old.shared_variables)
            fixture['shared_variables'][1].update(value='ready', data_type='string')
            new = Project.model_validate(fixture)
            manager = DebugManager(runtime)
            started = manager.start(new, 'main', {**INPUTS[0], 'counter': 'next'}, {}, {}, [])
            self.assertEqual(started['sharedVariables']['application'], {'counter': 'ready', 'kept': 'retained'})
            # An older execution keeps its declaration and cannot write into the new scope.
            variables.access('set_shared_variable', {'sharedVariableId': 'shared-counter', 'value': 99},
                             None, application=application, job={}, application_state=old_state,
                             declarations=old.shared_variables)
            debug = await manager.action(started['sessionId'], 'continue')
            self.assertEqual(debug['status'], 'completed', debug['logs'])
            self.assertEqual(debug['output']['application'], 'ready')
            after = await runtime.run(new.tasks[0], {**INPUTS[0], 'counter': 'done'}, project=new)
            self.assertEqual(after.status, 'completed', after.logs)
            self.assertEqual(after.output['application'], 'next')
        asyncio.run(drive())

    def standalone_results(self, compiler, suffix, fixture, inputs):
        code = '''
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
from application.main import run_task

async def main():
    print(json.dumps([await run_task('main', data) for data in json.loads(sys.argv[2])]))

asyncio.run(main())
'''
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / f'project.{suffix}'
            with ZipFile(archive, 'w') as stream:
                for name, body in compiler(fixture, {'local': []}).items():
                    stream.writestr(name, body)
            launched = subprocess.run([sys.executable, '-c', code, str(archive), json.dumps(inputs)], cwd=directory,
                                      text=True, capture_output=True, timeout=30)
            self.assertEqual(launched.returncode, 0, launched.stderr)
            return json.loads(launched.stdout)

    def test_standalone_archives_link_shared_schemas_and_preserve_scopes(self):
        for compiler, suffix in ((raw_python_files, 'pympkg'), (engine_python_files, 'pyifpkg')):
            with self.subTest(archive=suffix):
                self.assert_results(self.standalone_results(compiler, suffix, resource_bound_project(), INPUTS))

    def test_variable_xsd_catalog_in_run_debug_and_standalone_archives(self):
        fixture = resource_bound_project()
        root = fixture['schemas'][0]
        root.update(source_path='orders/orders.xsd', content='''<xs:schema
            xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:dep="urn:types">
            <xs:import namespace="urn:types"/>
            <xs:element name="other" type="xs:string"/>
            <xs:element name="order" type="dep:Order"/>
        </xs:schema>''')
        fixture['schemas'].extend([
            {'id': 'types', 'name': 'types.xsd', 'source_path': 'common/types.xsd', 'content': '''<xs:schema
                xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:types">
                <xs:include schemaLocation="parts/base.xsd"/>
            </xs:schema>'''},
            {'id': 'base', 'name': 'base.xsd', 'source_path': 'common/parts/base.xsd', 'content': '''<xs:schema
                xmlns:xs="http://www.w3.org/2001/XMLSchema">
                <xs:simpleType name="Order"><xs:restriction base="xs:positiveInteger"/></xs:simpleType>
            </xs:schema>'''},
            {'id': 'unrelated', 'name': 'base.xsd', 'source_path': 'unrelated/base.xsd', 'content': '''<xs:schema
                xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:unrelated"/>'''},
        ])
        task = fixture['tasks'][0]
        task['task_variables'] = [dict(name='orderInput', value='<order>1</order>', data_type='string',
                                       schema_id='multi', schema_root='order')]
        task['activities'].insert(-1, dict(id='Read-Task', name='Read-Task', type='basic',
                                         config=dict(operation='get_process_variable', variable='orderInput')))
        edge = next(edge for edge in task['transitions'] if edge['source'] == 'Read-Order')
        edge['target'] = 'Read-Task'
        task['transitions'].append(dict(id='task-end', source='Read-Task', target='End'))
        task['activities'][-1]['config']['inputMappings']['task'] = '${Read-Task.value}'
        project = Project.model_validate(fixture)

        async def drive():
            runtime = WorkflowRuntime()
            run = await runtime.run(project.tasks[0], INPUTS[0], project=project)
            self.assertEqual(run.status, 'completed', run.logs)
            manager = DebugManager(WorkflowRuntime())
            started = manager.start(project, 'main', INPUTS[0], {}, {}, [], pause_on_error=False)
            debug = await manager.action(started['sessionId'], 'continue')
            self.assertEqual(debug['status'], 'completed', debug['logs'])
            self.assertEqual(debug['output'], run.output)
            return run.output

        expected = asyncio.run(drive())
        self.assertEqual(expected['task'], '<order>1</order>')
        self.assertEqual(expected['order'], '<order>7</order>')
        for compiler, suffix in ((raw_python_files, 'pympkg'), (engine_python_files, 'pyifpkg')):
            with self.subTest(archive=suffix):
                self.assertEqual(self.standalone_results(compiler, suffix, fixture, INPUTS[:1]), [expected])
        # With an explicit location the compiler must resolve the include
        # relative to the importing schema, even when another file shares the basename.
        root['content'] = root['content'].replace('namespace="urn:types"/>',
                                                   'namespace="urn:types" schemaLocation="../common/types.xsd"/>')
        self.assertEqual(self.standalone_results(raw_python_files, 'pympkg', fixture, INPUTS[:1]), [expected])

    def test_project_save_export_and_validation_endpoint(self):
        from fastapi.testclient import TestClient
        from app.main import app

        fixture = shared_variable_project()
        fixture['id'] += f'-{uuid4().hex}'
        url = f"/api/projects/{fixture['id']}"
        client = TestClient(app)
        duplicate = {'name': 'counter', 'value': 1, 'data_type': 'integer'}
        rejected_task = client.post('/api/task-variables/validate', json={'variables': [duplicate, duplicate]})
        self.assertEqual(rejected_task.status_code, 422)
        self.assertIn('unique within a task', rejected_task.text)
        payload = {'variables': fixture['shared_variables'], 'schemas': fixture['schemas']}
        self.assertEqual(client.post('/api/shared-variables/validate', json=payload).status_code, 200)
        rejected = client.post('/api/shared-variables/validate', json={**payload, 'variables': [
            {**payload['variables'][-1], 'value': ['invalid']},
        ]})
        self.assertEqual(rejected.status_code, 422)
        self.assertIn('object initial value', rejected.text)
        rejected_shape = client.post('/api/shared-variables/validate', json={**payload, 'variables': [
            {**payload['variables'][-1], 'value': {'quantity': 'invalid'}},
        ]})
        self.assertEqual(rejected_shape.status_code, 422)
        self.assertIn('quantity', rejected_shape.text)
        try:
            response = client.post('/api/projects', json=fixture)
            self.assertEqual(response.status_code, 200, response.text)
            exported = client.get(f'{url}/export')
            self.assertEqual(exported.status_code, 200, exported.text if exported.status_code != 200 else '')
            with ZipFile(io.BytesIO(exported.content)) as archive:
                saved = Project.model_validate_json(archive.read('project.json'))
            self.assertEqual(saved.shared_variables, Project.model_validate(fixture).shared_variables)
        finally:
            client.delete(url)
