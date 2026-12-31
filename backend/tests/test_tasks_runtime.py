import io, json, tarfile, tempfile, unittest, zipfile
from pathlib import Path
import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.project_logging import close_project_log_handlers
from unittest.mock import patch

class TaskRuntimeTests(unittest.TestCase):
    def setUp(self): self.client = TestClient(app)

    def replace_import(self, files):
        # Importing over a saved project needs confirmation and keeps a backup; remove it here.
        import shutil
        from app import store
        response = self.client.post('/api/projects/import', data={'overwrite': 'true'}, files=files)
        backup = response.headers.get('x-mina-project-backup')
        if backup:
            shutil.rmtree(store.PROJECTS_DIR.parent / 'backups' / 'projects' / backup, ignore_errors=True)
        return response

    def test_duplicate_import_leaves_open_workspace_project_intact(self):
        project = self.project()
        self.assertEqual(self.client.post('/api/projects', json=project).status_code, 200)
        try:
            duplicate = {**project, 'name': 'Should not overwrite'}
            response = self.client.post('/api/projects/import', data={'open_project_ids': [project['id']]},
                files={'file': ('duplicate.json', json.dumps(duplicate), 'application/json')})
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()['detail'], {'code': 'project_open', 'projectId': project['id']})
            item = self.client.get(f"/api/projects/{project['id']}").json()
            self.assertEqual(item['name'], project['name'])
            summaries = self.client.get('/api/workspace/projects').json()
            summary = next(item for item in summaries if item['id'] == project['id'])
            self.assertTrue(summary.pop('changedAt'))
            self.assertEqual(summary, {'id': project['id'], 'name': project['name'], 'environment': 'local', 'tasks': len(project['tasks'])})
        finally:
            self.client.delete(f"/api/projects/{project['id']}")

    def test_duplicate_json_fields_never_redirect_import_or_overwrite_mappings(self):
        project = self.project()
        url = '/api/projects/' + project['id']
        self.assertEqual(self.client.post('/api/projects', json=project).status_code, 200)
        before = self.client.get(url).json()
        try:
            descriptor = json.dumps({**project, 'name':'Overwritten'})
            repeated = '{"id":"different",' + descriptor[1:]
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, 'w') as out:
                out.writestr('manifest.json', '{"format":"mina-project","format":"mina-project"}')
                out.writestr('project.json', descriptor)
            for name, data in [('duplicate.json', repeated), ('duplicate.mpackage', archive.getvalue()),
                               ('nested.json', '{"packaging":{"name":"first","name":"second"},' + descriptor[1:])]:
                result = self.client.post('/api/projects/import', files={'file':(name,data)})
                self.assertEqual(result.status_code, 400)
                self.assertIn('Duplicate JSON field', result.text)
                self.assertEqual(self.client.get(url).json(), before)
        finally:
            self.client.delete(url)

    def test_workspace_manifest_cannot_redirect_import_to_another_saved_id(self):
        project = self.project()
        url = '/api/projects/' + project['id']
        self.assertEqual(self.client.post('/api/projects', json=project).status_code, 200)
        try:
            raw = io.BytesIO()
            with zipfile.ZipFile(raw, 'w') as out:
                out.writestr('manifest.json', json.dumps({'format':'mina-project', 'projectId':'unrelated'}))
                out.writestr('project.json', json.dumps({**project, 'name':'Replaced'}))
            result = self.client.post('/api/projects/import', files={'file':('wrong.mpackage', raw.getvalue())})
            self.assertEqual(result.status_code, 400)
            self.assertIn('different project IDs', result.text)
            self.assertEqual(self.client.get(url).json()['name'], project['name'])
        finally:
            self.client.delete(url)

    def test_deployment_explorer_uses_read_only_projection(self):
        calls = []
        class ControlPlaneClient:
            def __init__(self, **options): calls.append(options)
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def get(self, url, headers):
                calls.append((url, headers))
                return httpx.Response(200, request=httpx.Request('GET', url), json=[
                    {'id': 'orders', 'application': 'Orders', 'environment': 'qa', 'state': 'RUNNING',
                     'machine': 'linux-qa', 'health': {'status': 'HEALTHY'}, 'privateMetadata': 'keep-on-control-plane'}
                ])

        url = '/api/control-plane/deployment-inventory'
        with patch('app.main.httpx.AsyncClient', ControlPlaneClient):
            response = self.client.post(url, json={'controlPlaneUrl': 'https://control.example/qa', 'credential': 'test-key'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {'deployments': [
                {'id': 'orders', 'application': 'Orders', 'environment': 'qa', 'state': 'RUNNING',
                 'dataPlaneId': 'linux-qa', 'health': 'HEALTHY'}
            ]})
            # Without a credential the Explorer shows the Sandbox only.
            self.assertEqual(self.client.post(url, json={'controlPlaneUrl': 'https://control.example'}).status_code, 200)
            self.assertEqual(calls[-1], ('https://control.example/api/sandbox/deployments', {}))
            self.assertEqual(self.client.post(url, json={'controlPlaneUrl': 'http://control.example', 'credential': 'test-key'}).status_code, 400)
        self.assertFalse(calls[0]['follow_redirects'])
        self.assertEqual(calls[1], ('https://control.example/qa/api/deployments', {'x-control-plane-key': 'test-key'}))

    def test_activity_testing_starts_paused_and_accepts_whole_payload(self):
        self.assertEqual(self.client.post('/api/projects', json=self.project()).status_code, 200)
        session = None
        try:
            with patch('app.main._start_continuous_listener') as listener:
                response = self.client.post('/api/projects/task-runtime-test/debug', json={
                    'task_id': 'main', 'input': {}, 'test_mode': True})
                self.assertEqual(response.status_code, 200, response.text)
                state = response.json()
                session = state['sessionId']
                self.assertEqual(state['status'], 'paused')
                self.assertEqual(state['currentActivityId'], 's')
                listener.assert_not_called()
            endpoint = f'/api/debug/{session}/action'
            edited = self.client.post(endpoint, json={'action': 'set_value', 'path': 'input', 'value': None})
            self.assertEqual(edited.status_code, 200, edited.text)
            self.assertIsNone(edited.json()['variables']['input'])
            tested = self.client.post(endpoint, json={'action': 'test_activity', 'activity_id': 's', 'value': [1, 2]})
            self.assertEqual(tested.status_code, 200, tested.text)
            self.assertEqual(tested.json()['lastActivityTest']['output'], [1, 2])
            self.assertEqual(tested.json()['currentActivityId'], 's')
        finally:
            if session: self.client.post(f'/api/debug/{session}/action', json={'action': 'stop'})
            self.client.delete('/api/projects/task-runtime-test')

    def test_package_failure_reports_cause_and_persists_diagnostics(self):
        self.assertEqual(self.client.post('/api/projects', json=self.project()).status_code, 200)
        try:
            with tempfile.TemporaryDirectory() as folder, \
                 patch('app.main._project_log_directory', return_value=folder), \
                 patch('app.main.build_deployment_archive', side_effect=FileNotFoundError('Python engine source is missing')):
                response = self.client.get('/api/projects/task-runtime-test/package?archive=python&environment=local')
                self.assertEqual(response.status_code, 500)
                self.assertIn('Python engine source is missing', response.json()['detail'])
                self.assertIn('See project log:', response.json()['detail'])
                log_path = Path(folder) / 'Task-Runtime-Test' / 'Task-Runtime-Test.log'
                self.assertTrue(log_path.exists())
                entry = json.loads(log_path.read_text(encoding='utf-8').splitlines()[-1])
                self.assertEqual(entry['kind'], 'packaging')
                self.assertIn('FileNotFoundError', entry['traceback'])
                close_project_log_handlers('task-runtime-test')
        finally:
            self.client.delete('/api/projects/task-runtime-test')

    def project(self):
        return {
            'id':'task-runtime-test','name':'Task Runtime Test','description':'',
            'resources':[{'id':'k1','type':'kafka','name':'Local Kafka','config':{'mode':'memory'}}],
            'properties':{'local':[],'dev':[],'qa':[],'pre':[],'production':[]},'active_environment':'local','schemas':[],
            'tasks':[
                {'id':'main','name':'Starter','kind':'starter','activities':[
                    {'id':'s','type':'start','name':'Start','position':{'x':0,'y':0},'config':{}},
                    {'id':'c','type':'call_task','name':'Call child','position':{'x':1,'y':0},'config':{'taskId':'child','inputMappings':{'value':'${input.value}'}}},
                    {'id':'p','type':'kafka','name':'Publish','position':{'x':2,'y':0},'config':{'operation':'publish','resourceId':'k1','topic':'orders','message':'${last}'}},
                    {'id':'r','type':'kafka','name':'Receive','position':{'x':3,'y':0},'config':{'operation':'receive','resourceId':'k1','topic':'orders','maxMessages':1}},
                    {'id':'e','type':'end','name':'End','position':{'x':4,'y':0},'config':{}}],
                 'transitions':[{'id':'1','source':'s','target':'c'},{'id':'2','source':'c','target':'p'},{'id':'3','source':'p','target':'r'},{'id':'4','source':'r','target':'e'}]},
                {'id':'child','name':'Child','kind':'subtask','activities':[
                    {'id':'cs','type':'start','name':'Start','position':{'x':0,'y':0},'config':{'interfaceSchemaText':'{"type":"object","properties":{"value":{"type":"integer"}}}'}},
                    {'id':'ce','type':'end','name':'End','position':{'x':1,'y':0},'config':{'interfaceSchemaText':'{"type":"object","properties":{"answer":{"type":"object","properties":{"value":{"type":"integer"}}}}}', 'inputMappings':{'answer.value':'${input.value}'}}}],
                 'transitions':[{'id':'c1','source':'cs','target':'ce'}]}
            ],'active_task_id':'main'
        }

    def test_subtask_messaging_export_import_and_debug(self):
        payload = self.project()
        payload['properties']['production'] = [{'key':'custom.password','value':'do-not-package','data_type':'password'}]
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        result = self.client.post('/api/projects/task-runtime-test/run', json={'task_id':'main','input':{'value':42},'environment':'local'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['status'], 'completed')
        self.assertEqual(result.json()['output']['count'], 1)
        self.assertEqual(result.json()['activity_outputs']['c']['output'], {'answer': {'value': 42}})
        self.assertEqual(result.json()['task_outputs']['child']['output'], {'answer': {'value': 42}})
        exported = self.client.get('/api/projects/task-runtime-test/export')
        self.assertEqual(exported.status_code, 200)
        self.assertIn('filename="Task-Runtime-Test.mpackage"', exported.headers['content-disposition'])
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            self.assertIn('tasks/child.json', archive.namelist())
            self.assertIn('resources/kafka/k1.json', archive.namelist())
        imported = self.replace_import({'file':('project.mpackage', exported.content, 'application/zip')})
        self.assertEqual(imported.status_code, 200)
        self.assertEqual(imported.headers['x-mina-project-source'], 'package')
        self.assertEqual(len(imported.json()['tasks']), 2)
        for legacy_name in ('project.ifproject', 'project.ifpackage'):
            legacy = self.replace_import({'file':(legacy_name, exported.content, 'application/zip')})
            self.assertEqual(legacy.status_code, 200, legacy.text)
        debug = self.client.post('/api/projects/task-runtime-test/debug', json={'task_id':'main','input':{'value':42},'breakpoints':['c']})
        self.assertEqual(debug.status_code, 200)
        stepped = self.client.post(f"/api/debug/{debug.json()['sessionId']}/action", json={'action':'step_over'})
        self.assertEqual(stepped.status_code, 200)
        self.assertEqual(stepped.json()['currentActivityId'], 'c')
        entered = self.client.post(f"/api/debug/{debug.json()['sessionId']}/action", json={'action':'step_in'})
        self.assertEqual(entered.json()['currentTaskId'], 'child')
        self.assertEqual(entered.json()['currentActivityId'], 'cs')
        child_step = self.client.post(f"/api/debug/{debug.json()['sessionId']}/action", json={'action':'step_over'})
        self.assertEqual(child_step.json()['currentActivityId'], 'ce')
        returned = self.client.post(f"/api/debug/{debug.json()['sessionId']}/action", json={'action':'step_out'})
        self.assertEqual(returned.json()['currentTaskId'], 'main')
        self.assertEqual(returned.json()['currentActivityId'], 'p')
        captured = returned.json()['taskOutputs']
        self.assertEqual(captured['child']['input'], {'value': 42})
        self.assertEqual(captured['child']['activities']['ce']['output'], {'answer': {'value': 42}})
        self.assertEqual(captured['main']['activities']['c']['calledTaskId'], 'child')
        self.assertEqual(captured['main']['activities']['c']['input'], {'value': 42})
        self.assertEqual(returned.json()['activityOutputs']['c']['output'], {'answer': {'value': 42}})
        json_file = self.client.get('/api/projects/task-runtime-test/json')
        self.assertEqual(json_file.status_code, 200)
        self.assertEqual(json.loads(json_file.content)['id'], 'task-runtime-test')
        json_import = self.replace_import({'file': ('project.json', json_file.content, 'application/json')})
        self.assertEqual(json_import.status_code, 200)
        self.assertEqual(json_import.headers['x-mina-project-source'], 'json')
        mina_package = self.client.get('/api/projects/task-runtime-test/package?target=cloud&environment=production')
        self.assertEqual(mina_package.status_code, 200)
        self.assertIn('filename="task-runtime-test-1.0.0-cloud.mpkg"', mina_package.headers['content-disposition'])
        retired = self.client.get('/api/projects/task-runtime-test/package?target=cloud&environment=production&archive=ifpkg')
        self.assertEqual(retired.status_code, 400, retired.text)
        cloud_package = self.client.get('/api/projects/task-runtime-test/package?target=cloud&environment=production&archive=zip')
        self.assertEqual(cloud_package.status_code, 200)
        self.assertIn('filename="task-runtime-test-1.0.0-cloud.zip"', cloud_package.headers['content-disposition'])
        self.assertNotIn(b'do-not-package', cloud_package.content)
        with zipfile.ZipFile(io.BytesIO(cloud_package.content)) as archive:
            names = archive.namelist()
            self.assertIn('deployment/cloud/Dockerfile', names)
            self.assertIn('deployment/cloud/configmap.yaml', names)
            self.assertIn('deployment/cloud/secret.yaml', names)
            self.assertIn('deployment/cloud/deployment.yaml', names)
            self.assertNotIn('deployment/cloud/service.yaml', names)
            self.assertIn('deployment/cloud/hpa.yaml', names)
            self.assertIn('deployment/cloud/kustomization.yaml', names)
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['target'], 'cloud')
            self.assertIn('deployment', manifest['selectedArtifacts'])
            self.assertNotIn('service', manifest['selectedArtifacts'])
        selected_cloud = self.client.get('/api/projects/task-runtime-test/package?target=cloud&environment=production&archive=mpkg&artifacts=deployment,service')
        self.assertEqual(selected_cloud.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(selected_cloud.content)) as archive:
            self.assertIn('deployment/cloud/deployment.yaml', archive.namelist())
            self.assertNotIn('deployment/cloud/service.yaml', archive.namelist())
            self.assertNotIn('deployment/cloud/Dockerfile', archive.namelist())
            self.assertNotIn('deployment/cloud/secret.yaml', archive.namelist())
        on_prem_package = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environment=production&archive=tar.gz')
        self.assertEqual(on_prem_package.status_code, 200)
        with tarfile.open(fileobj=io.BytesIO(on_prem_package.content), mode='r:gz') as archive:
            self.assertIsNotNone(archive.getmember('deployment/on-prem/application.json'))
            self.assertIsNotNone(archive.getmember('deployment/on-prem/environment.properties'))
            self.assertIsNotNone(archive.getmember('deployment/on-prem/deploy.sh'))
            self.assertIsNotNone(archive.getmember('deployment/on-prem/install.sh'))
            self.assertIsNotNone(archive.getmember('deployment/on-prem/deploy.ps1'))
            self.assertIsNotNone(archive.getmember('deployment/on-prem/install.ps1'))
            self.assertIsNotNone(archive.getmember('deployment/on-prem/start.ps1'))
        deployed_import = self.replace_import({'file': ('deployment.zip', mina_package.content, 'application/zip')})
        self.assertEqual(deployed_import.status_code, 200)
        self.assertEqual(deployed_import.headers['x-mina-project-source'], 'import')
        deleted = self.client.delete('/api/projects/task-runtime-test')
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get('/api/projects/task-runtime-test').status_code, 404)

    def test_success_fans_out_to_all_parallel_branches(self):
        payload = self.project()
        task = payload['tasks'][0]
        task['activities'] = [
            {'id':'s','type':'start','name':'Start','config':{}},
            {'id':'fan','type':'log','name':'Fan out','config':{'message':'fan'}},
            {'id':'a','type':'log','name':'Branch A','config':{'message':'a'}},
            {'id':'b','type':'log','name':'Branch B','config':{'message':'b'}},
            {'id':'e','type':'end','name':'End','config':{}},
        ]
        task['transitions'] = [
            {'id':'1','source':'s','target':'fan'},
            {'id':'2','source':'fan','target':'a','type':'success'},
            {'id':'3','source':'fan','target':'b','type':'success'},
            {'id':'4','source':'a','target':'e'},
            {'id':'5','source':'b','target':'e'},
        ]
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        result = self.client.post('/api/projects/task-runtime-test/run', json={'task_id':'main','input':{},'environment':'local'})
        self.assertEqual(result.status_code, 200)
        body = result.json()
        self.assertEqual(body['status'], 'completed')
        self.assertIn('a', body['activity_outputs'])
        self.assertIn('b', body['activity_outputs'])
        self.assertIsNotNone(body['activity_outputs']['a']['output'])
        self.assertIsNotNone(body['activity_outputs']['b']['output'])
        debug = self.client.post('/api/projects/task-runtime-test/debug', json={'task_id':'main','input':{}})
        self.assertEqual(debug.status_code, 200)
        debug_run = self.client.post(f"/api/debug/{debug.json()['sessionId']}/action", json={'action':'continue'})
        self.assertEqual(debug_run.status_code, 200)
        self.assertEqual(debug_run.json()['status'], 'completed')
        self.assertIn('a', debug_run.json()['activityOutputs'])
        self.assertIn('b', debug_run.json()['activityOutputs'])

    def test_dynamic_subtask_override_is_resolved_from_environment_properties(self):
        payload = self.project()
        payload['tasks'][1]['name'] = 'Child-Flow'
        payload['properties']['local'] = [{'key':'routing.targetTask','value':'Child Flow','data_type':'string'}]
        call = next(item for item in payload['tasks'][0]['activities'] if item['type'] == 'call_task')
        call['config']['taskId'] = 'missing-static-fallback'
        call['config']['dynamicTaskId'] = '${properties.routing.targetTask}'
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        result = self.client.post('/api/projects/task-runtime-test/run', json={'task_id':'main','input':{'value':42},'environment':'local'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['activity_outputs']['c']['output'], {'answer': {'value': 42}})
        self.client.delete('/api/projects/task-runtime-test')

    def test_multi_environment_package_has_common_application_and_profile_specific_descriptors(self):
        payload = self.project()
        payload['properties']['dev'] = [{'key':'service.url','value':'https://dev.example','data_type':'string'}, {'key':'service.password','value':'dev-secret','data_type':'password'}]
        payload['properties']['qa'] = [{'key':'service.url','value':'https://qa.example','data_type':'string'}, {'key':'service.password','value':'qa-secret','data_type':'password'}]
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        response = self.client.get('/api/projects/task-runtime-test/package?target=cloud&environments=dev,qa&archive=mpkg&artifacts=configmap,secret,deployment,service,package')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(b'dev-secret', response.content); self.assertNotIn(b'qa-secret', response.content)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = archive.namelist()
            self.assertIn('application/project.json', names)
            self.assertIn('environments/dev.json', names); self.assertIn('environments/qa.json', names)
            self.assertIn('deployment/cloud/profiles/dev/configmap.yaml', names)
            self.assertIn('deployment/cloud/profiles/qa/configmap.yaml', names)
            self.assertIn('deployment/cloud/profiles/dev/deployment.yaml', names)
            self.assertIn('deployment/cloud/profiles/qa/secret.yaml', names)
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['environments'], ['dev', 'qa'])
            self.assertEqual(json.loads(archive.read('application/project.json'))['properties'].keys(), {'dev', 'qa'})
            self.assertIn(b'https://dev.example', archive.read('deployment/cloud/profiles/dev/configmap.yaml'))
            self.assertIn(b'https://qa.example', archive.read('deployment/cloud/profiles/qa/configmap.yaml'))
        self.client.delete('/api/projects/task-runtime-test')

    def test_package_includes_selected_starters_and_only_transitive_subtask_dependencies(self):
        payload = self.project()
        payload['tasks'].extend([
            {'id':'secondary','name':'Secondary Starter','kind':'starter','activities':[{'id':'ss','type':'start','name':'Start','position':{'x':0,'y':0},'config':{}},{'id':'se','type':'end','name':'End','position':{'x':1,'y':0},'config':{}}], 'transitions':[{'id':'s1','source':'ss','target':'se'}]},
            {'id':'orphan','name':'Unused Sub Task','kind':'subtask','activities':[{'id':'os','type':'start','name':'Start','position':{'x':0,'y':0},'config':{}},{'id':'oe','type':'end','name':'End','position':{'x':1,'y':0},'config':{}}], 'transitions':[{'id':'o1','source':'os','target':'oe'}]},
        ])
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        response = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environments=dev&starters=main&archive=mpkg')
        self.assertEqual(response.status_code, 200, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = archive.namelist()
            self.assertIn('application/tasks/main.json', names)
            self.assertIn('application/tasks/child.json', names)
            self.assertNotIn('application/tasks/secondary.json', names)
            self.assertNotIn('application/tasks/orphan.json', names)
            project = json.loads(archive.read('application/project.json'))
            self.assertEqual([task['id'] for task in project['tasks']], ['main', 'child'])
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['starterTaskIds'], ['main'])
            self.assertEqual(manifest['includedTaskIds'], ['main', 'child'])
        self.client.delete('/api/projects/task-runtime-test')

    def test_package_omits_open_unselected_task_from_legacy_process_and_secrets(self):
        from app.main import Project, build_deployment_archive, packaging_task_closure
        payload = self.project()
        payload['tasks'].append(dict(id='other', name='Other', kind='starter', activities=[
            dict(id='private', name='EXCLUDED-MARKER', type='http', config={'password':'do-not-package'})]))
        payload['active_task_id'] = 'other'
        project = Project.model_validate(payload)
        selected, _, _ = packaging_task_closure(project, ['main'], ['qa'])
        self.assertEqual(selected.process.id, 'main')
        selected.tasks[0].activities.clear()
        self.assertTrue(project.tasks[0].activities)
        self.assertEqual(project.process.id, 'other')
        raw = build_deployment_archive(project, 'on-prem', ['qa'], ['main'], 'mpkg', set())[0]
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            descriptor = archive.read('application/project.json')
            self.assertNotIn(b'EXCLUDED-MARKER', descriptor)
            self.assertEqual(json.loads(descriptor)['process']['id'], 'main')
            self.assertNotIn(b'process.activities', archive.read('deployment/secrets.required.json'))

    def test_package_scope_previews_selected_profiles_without_saving_the_draft(self):
        payload = self.project()
        try:
            self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
            alternative = {'id': 'alternate', 'name': 'Alternate', 'kind': 'subtask', 'activities': [
                {'id': 'start', 'type': 'start', 'name': 'Start'}, {'id': 'end', 'type': 'end', 'name': 'End'}],
                'transitions': [{'id': 'next', 'source': 'start', 'target': 'end'}]}
            payload['tasks'].append(alternative)
            payload['tasks'][0]['activities'][1]['config']['dynamicTaskId'] = '${properties.selected.task}'
            payload['properties']['qa'] = [{'key': 'selected.task', 'value': 'alternate'}]
            url = '/api/projects/task-runtime-test/package/scope'
            local_tasks, qa_tasks = ['main', 'child'], ['main', 'child', 'alternate']
            for tasks_by_environment in ({'local': local_tasks}, {'qa': qa_tasks}, {'local': local_tasks, 'qa': qa_tasks}):
                environments = list(tasks_by_environment)
                response = self.client.post(url, json={'project': payload, 'starterTaskIds': ['main'], 'environments': environments})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), {'starterTaskIds': ['main'], 'includedTaskIds': max(tasks_by_environment.values(), key=len),
                                                   'environments': environments, 'taskIdsByEnvironment': tasks_by_environment})
            self.assertEqual(self.client.post(url, json={'project': payload, 'environments': ['no-such-profile']}).status_code, 400)
            persisted = self.client.get('/api/projects/task-runtime-test').json()['tasks']
            self.assertEqual({task['id'] for task in persisted}, {'main', 'child'})
            self.assertNotIn('dynamicTaskId', next(task for task in persisted if task['id'] == 'main')['activities'][1]['config'])
        finally:
            self.client.delete('/api/projects/task-runtime-test')

    def test_python_archive_contains_direct_async_source_without_mina_descriptors(self):
        self.assertEqual(self.client.post('/api/projects', json=self.project()).status_code, 200)
        response = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environments=dev&starters=main&archive=python')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('filename="task-runtime-test-1.0.0-on-prem.pympkg"', response.headers['content-disposition'])
        with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = archive.namelist()
            self.assertIn('application/main.py', names)
            self.assertIn('application/tasks/task_0_main.py', names)
            self.assertIn('application/tasks/task_1_child.py', names)
            self.assertIn('application/engine/runtime.py', names)
            self.assertIn('application/project.py', names)
            self.assertNotIn('application/project.json', names)
            self.assertNotIn('application/tasks/main.json', names)
            self.assertNotIn('application/resources/kafka/k1.json', names)
            self.assertNotIn('application/python/mina_dsl.py', names)
            self.assertIn(b'async def run(initial=', archive.read('application/tasks/task_0_main.py'))
            task_source = archive.read('application/tasks/task_0_main.py')
            self.assertIn(b"Activity(\n        id='s'", task_source)
            self.assertNotIn(b'Activity(**', task_source)
            self.assertNotIn(b'position=', task_source)
            self.assertIn(b"operation='publish'", task_source)
            self.assertNotIn(b'Project(**', archive.read('application/project.py'))
            self.assertIn('legal/SBOM.cdx.json', names)
            self.assertIn('legal/THIRD_PARTY_NOTICES.txt', names)
            self.assertTrue(all(name.endswith('.py') or name in ('manifest.json', 'README.md', 'requirements.txt', 'constraints.txt', 'Dockerfile', '.dockerignore', 'service.sh') or name.startswith('legal/') for name in names))
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['runtime'], 'python-async-standalone')
            self.assertEqual(manifest['pythonSource']['entrypoint'], 'application/main.py')
            self.assertEqual(manifest['pythonSource']['mode'], 'engine')
            archive.extractall(folder)
            import subprocess, sys
            result = subprocess.run([sys.executable, '-m', 'application.main', '--environment', 'dev', '--task', 'main', '--input', '{"value":42}'], cwd=folder, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['count'], 1)
        normal = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environments=dev&starters=main&archive=mpkg')
        self.assertEqual(normal.status_code, 200, normal.text)
        with zipfile.ZipFile(io.BytesIO(normal.content)) as archive:
            self.assertIn('application/project.json', archive.namelist())
            self.assertNotIn('application/python/project.py', archive.namelist())
        self.client.delete('/api/projects/task-runtime-test')

    def test_modern_debugger_conditions_watches_edit_and_run_to(self):
        self.assertEqual(self.client.post('/api/projects', json=self.project()).status_code, 200)
        try:
            started = self.client.post('/api/projects/task-runtime-test/debug', json={
                'task_id':'main', 'input':{'value':42}, 'breakpoints':['p'],
                'breakpoint_conditions':{'p':'${last.answer.value} == 42'},
                'watches':['${last.answer.value}', '${vars.threshold}'], 'pause_on_error':True,
            })
            self.assertEqual(started.status_code, 200, started.text)
            session_id = started.json()['sessionId']
            paused = self.client.post(f'/api/debug/{session_id}/action', json={'action':'continue'})
            self.assertEqual(paused.status_code, 200, paused.text)
            self.assertEqual(paused.json()['status'], 'paused')
            self.assertEqual(paused.json()['currentActivityId'], 'p')
            self.assertEqual(paused.json()['pauseReason'], 'conditional-breakpoint:p')
            self.assertEqual(paused.json()['watchValues'][0]['value'], 42)

            changed = self.client.post(f'/api/debug/{session_id}/action', json={'action':'set_value', 'path':'vars.threshold', 'value':100})
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertEqual(changed.json()['variables']['vars']['threshold'], 100)
            evaluated = self.client.post(f'/api/debug/{session_id}/action', json={'action':'evaluate', 'expression':'${vars.threshold}'})
            self.assertEqual(evaluated.json()['lastEvaluation']['value'], 100)
            configured = self.client.post(f'/api/debug/{session_id}/action', json={'action':'configure', 'breakpoints':[], 'watches':['${vars.threshold}'], 'pause_on_error':False})
            self.assertFalse(configured.json()['pauseOnError'])
            self.assertEqual(configured.json()['breakpoints'], [])

            run_to = self.client.post(f'/api/debug/{session_id}/action', json={'action':'run_to', 'activity_id':'r'})
            self.assertEqual(run_to.json()['status'], 'paused')
            self.assertEqual(run_to.json()['currentActivityId'], 'r')
            self.assertEqual(run_to.json()['pauseReason'], 'run-to:r')
            stopped = self.client.post(f'/api/debug/{session_id}/action', json={'action':'stop'})
            self.assertEqual(stopped.json()['status'], 'stopped')
        finally:
            self.client.delete('/api/projects/task-runtime-test')

    def test_retired_python_request_uses_engine_with_qualification(self):
        self.assertEqual(self.client.post('/api/projects', json=self.project()).status_code, 200)
        try:
            response = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environments=dev&starters=main&archive=python-direct')
            self.assertEqual(response.status_code, 200, response.text)
            with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                names = archive.namelist()
                self.assertIn('application/main.py', names)
                self.assertIn('run.py', names)
                self.assertIn('__main__.py', names)
                self.assertIn('application/engine/runtime.py', names)
                self.assertIn('legal/SBOM.cdx.json', names)
                self.assertIn('legal/THIRD_PARTY_NOTICES.txt', names)
                self.assertTrue(all(name.endswith('.py') or name in ('manifest.json', 'README.md', 'requirements.txt', 'constraints.txt', 'Dockerfile', '.dockerignore', 'service.sh') or name.startswith('legal/') for name in names))
                source = archive.read('application/tasks/task_0_main.py')
                self.assertIn(b'success(step_call_child, step_publish', source)
                self.assertNotIn(b'TRANSITIONS =', source)
                self.assertNotIn(b'Activity(**', source)
                python_source = json.loads(archive.read('manifest.json'))['pythonSource']
                self.assertEqual(python_source['mode'], 'engine')
                self.assertEqual(python_source['scriptEntrypoint'], 'run.py')
                self.assertEqual(python_source['preflightCommand'], 'python run.py --check')
                self.assertIn('application/diagnostics.py', names)
                archive.extractall(folder)
                import subprocess, sys
                result = subprocess.run([sys.executable, '-m', 'application.main', '--environment', 'dev', '--task', 'main', '--input', '{"value":42}'], cwd=folder, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['count'], 1)
                preflight = subprocess.run([sys.executable, '-m', 'application.main', '--check'], cwd=folder, capture_output=True, text=True, timeout=20)
                self.assertEqual(preflight.returncode, 0, preflight.stderr)
                self.assertTrue(json.loads(preflight.stdout)['ready'])
                archive_path = Path(folder) / 'engine.pympkg'
                archive_path.write_bytes(response.content)
                result = subprocess.run([sys.executable, str(archive_path), '--task', 'main', '--input', '{"value":42}'], capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['count'], 1)
                self.assertIn('qualificationCommand', python_source)
                result = subprocess.run([sys.executable, str(archive_path), '--qualify-task', 'child',
                    '--iterations', '5', '--concurrency', '2', '--input', '{"value":42}'],
                    capture_output=True, text=True, timeout=25)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report['successes'], 5)
                self.assertEqual(report['concurrency'], 2)
                self.assertIn('p95', report['latencyMs'])
        finally:
            self.client.delete('/api/projects/task-runtime-test')

    def test_python_archives_use_first_packaged_profile_and_supply_preflight(self):
        import os
        import subprocess
        import sys

        payload = self.project()
        for profile, value in (('qa', 41), ('dev', 22)):
            payload['properties'][profile] = [{'key': 'export.value', 'value': value, 'data_type': 'integer'}]
        payload['tasks'][1]['activities'][1]['config']['inputMappings'] = {'answer.value': '${properties.export.value}'}
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        env = {key: value for key, value in os.environ.items() if key not in ('MINA_ENVIRONMENT', 'MINA_SECRET_FILE', 'MINA_SECRET_VALUES')}
        try:
            for mode in ('engine', 'direct'):
                with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                    url = f'/api/projects/task-runtime-test/package?environments=qa,dev&starters=main&archive=python-{mode}'
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200, response.text)
                    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                        self.assertIsNone(archive.testzip())
                        manifest = json.loads(archive.read('manifest.json'))
                        source = manifest['pythonSource']
                        self.assertEqual(source['defaultEnvironment'], 'qa')
                        self.assertEqual(manifest['environments'], ['qa', 'dev'])
                        self.assertEqual(source['scriptEntrypoint'], 'run.py')
                        self.assertEqual(source['zipEntrypoint'], '__main__.py')
                        records = {'manifest.json', 'README.md', 'requirements.txt', 'constraints.txt', 'Dockerfile', '.dockerignore', 'service.sh', 'legal/README.txt', 'legal/DEPENDENCIES.json',
                                   'legal/SBOM.cdx.json', 'legal/THIRD_PARTY_NOTICES.txt'}
                        self.assertEqual({name for name in archive.namelist() if not name.endswith('.py')}, records)
                        archive.extractall(folder)
                    cli = [sys.executable, 'run.py', '--task', 'child']
                    for options, value in (([], 41), (['--environment', 'dev'], 22)):
                        run = subprocess.run([*cli, *options], cwd=folder, env=env, capture_output=True, text=True, timeout=20)
                        self.assertEqual(run.returncode, 0, run.stderr)
                        self.assertEqual(json.loads(run.stdout), {'answer': {'value': value}})
                    diagnostic = [sys.executable, '-m', 'application.diagnostics']
                    ready = subprocess.run(diagnostic, cwd=folder, env=env, capture_output=True, text=True, timeout=20)
                    self.assertEqual(ready.returncode, 0, ready.stderr + ready.stdout)
                    self.assertTrue(json.loads(ready.stdout)['ready'])
                    archive_path = Path(folder) / f'{mode}.pympkg'
                    archive_path.write_bytes(response.content)
                    # Run outside the extraction directory so Python can load only the ZIP archive.
                    with tempfile.TemporaryDirectory() as working_directory:
                        run = subprocess.run([sys.executable, str(archive_path), '--task', 'child'], cwd=working_directory,
                                             env=env, capture_output=True, text=True, timeout=20)
                        self.assertEqual(run.returncode, 0, run.stderr)
                        self.assertEqual(json.loads(run.stdout), {'answer': {'value': 41}})
                    if mode == 'engine':
                        empty = subprocess.run([sys.executable, '-E', '-S', str(archive_path), '--check'], cwd=folder,
                                               env=env, capture_output=True, text=True, timeout=20)
                        self.assertEqual(empty.returncode, 2, empty.stderr)
                        self.assertIn('pydantic', json.loads(empty.stdout)['failures'][0]['required'])
        finally:
            self.client.delete('/api/projects/task-runtime-test')

    def test_python_archive_preflight_checks_only_reachable_connections(self):
        import subprocess
        import sys

        payload = self.project()
        missing_certificate = 'missing-inbound-certificate.pem'
        payload['resources'].append({'id': 'http-qa', 'name': 'QA HTTP', 'type': 'http',
                                     'config': {'certificateFile': missing_certificate, 'password': 'qa-inline-secret'}})
        payload['tasks'].append({'id': 'hosted', 'name': 'Hosted', 'kind': 'starter', 'activities': [
            {'id': 'listener', 'name': 'Listener', 'type': 'http_listener',
             'config': {'operation': 'listen', 'resourceId': '${properties.listener.connection}'}},
        ], 'transitions': []})
        payload['properties']['dev'].append({'key': 'listener.connection', 'value': 'http-qa'})
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        try:
            for mode in ('engine', 'direct'):
                for starter, expected_status in (('main', 0), ('hosted', 2)):
                    with self.subTest(mode=mode, starter=starter), tempfile.TemporaryDirectory() as folder:
                        response = self.client.get('/api/projects/task-runtime-test/package',
                                                   params={'environment': 'dev', 'starters': starter,
                                                           'archive': f'python-{mode}'})
                        self.assertEqual(response.status_code, 200, response.text)
                        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                            manifest = json.loads(archive.read('manifest.json'))
                            self.assertTrue(all(b'qa-inline-secret' not in archive.read(name) for name in archive.namelist()))
                        expected_paths = [missing_certificate] if expected_status else []
                        self.assertEqual(manifest['pythonSource']['externalFiles'], expected_paths)
                        expected_secrets = ['resources.http-qa.config.password'] if expected_status else []
                        self.assertEqual(manifest['secretKeys'], expected_secrets)
                        archive_path = Path(folder) / 'workflow.pympkg'
                        archive_path.write_bytes(response.content)
                        run = subprocess.run([sys.executable, str(archive_path), '--check', '--environment', 'dev'],
                                             cwd=folder, capture_output=True, text=True, timeout=20)
                        self.assertEqual(run.returncode, expected_status, run.stdout + run.stderr)
                        report = json.loads(run.stdout)
                        self.assertEqual(report['ready'], expected_status == 0)
                        # Preflight also names the removed secret the deployment did not supply.
                        self.assertEqual([item['name'] for item in report['failures']], expected_secrets + expected_paths)
        finally:
            self.client.delete('/api/projects/task-runtime-test')

    def test_python_rejects_malformed_transaction_group(self):
        payload = self.project()
        payload['tasks'][0]['groups'] = [{'id': 'g1', 'type': 'transaction_jdbc', 'name': 'Transaction', 'member_activity_ids': ['c', 'p']}]
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        try:
            response = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environments=dev&starters=main&archive=python-direct')
            self.assertEqual(response.status_code, 400)
            self.assertIn('JDBC transaction loop needs JDBC activities', response.json()['detail'])
        finally:
            self.client.delete('/api/projects/task-runtime-test')

    def test_raw_python_packages_groups_with_the_full_python_engine(self):
        payload = self.project()
        payload['tasks'][0]['groups'] = [{'id': 'g1', 'type': 'scope', 'name': 'Transaction', 'member_activity_ids': ['c', 'p']}]
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        response = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environment=dev&archive=python')
        self.assertEqual(response.status_code, 200, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
            self.assertIn(b"group_transaction = GroupDefinition(\n        id=id_group_transaction,", bundle.read('application/tasks/task_0_main.py'))
            self.assertIn('application/engine/runtime.py', bundle.namelist())
        normal = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environment=dev&archive=mpkg')
        self.assertEqual(normal.status_code, 200)
        self.client.delete('/api/projects/task-runtime-test')

    def test_python_export_tokenize_reference_is_not_an_inline_token(self):
        from app.main import build_deployment_archive
        from app.models import Project
        from fastapi import HTTPException
        model = Project.model_validate(self.project())
        cfg = model.tasks[0].activities[-1].config
        for mode in ('engine','direct'):
            cfg['inputMappings'] = {'result.tokenize':'tokenize(${input.data}, ${input.delimiter})'}
            content, _, _, manifest = build_deployment_archive(model,'on-prem',['dev'],None,'python-'+mode,None)
            self.assertFalse(any('tokenize' in key for key in manifest['secretKeys']))
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                self.assertTrue(any(b'tokenize(' in archive.read(k) for k in archive.namelist() if k.startswith('application/tasks/')))
            for target in ('result.tokenize','result.accessToken','secret.tokenize'):
                cfg['inputMappings'] = {target:'inline-value'}
                with self.assertRaises(HTTPException):
                    build_deployment_archive(model,'on-prem',['dev'],None,'python-'+mode,None)

    def test_python_export_preserves_dynamic_delivery_tokens_and_rejects_literals(self):
        from app.main import build_deployment_archive
        from app.models import Project
        from fastapi import HTTPException

        payload = self.project()
        activity = {'id': 'reject', 'name': 'Reject', 'type': 'amqp',
                    'config': {'operation': 'dead_letter', 'inputMappings': {'settlementToken': '${last.settlementToken}'}}}
        payload['tasks'][0]['activities'].append(activity)
        for mode in ('engine', 'direct'):
            with self.subTest(mode=mode):
                project = Project.model_validate(payload)
                content, _, _, manifest = build_deployment_archive(project, 'on-prem', ['dev'], None, f'python-{mode}', None)
                self.assertFalse(any('settlementToken' in key for key in manifest['secretKeys']))
                with zipfile.ZipFile(io.BytesIO(content)) as bundle:
                    self.assertTrue(any(b'last.settlementToken' in bundle.read(name)
                                        for name in bundle.namelist() if name.endswith('.py')))
                invalid = project.model_copy(deep=True)
                invalid.tasks[0].activities[-1].config['inputMappings']['settlementToken'] = 'inline-token-value'
                with self.assertRaises(HTTPException) as error:
                    build_deployment_archive(invalid, 'on-prem', ['dev'], None, f'python-{mode}', None)
                self.assertEqual(error.exception.status_code, 400)
                self.assertNotIn('inline-token-value', error.exception.detail)

    def test_deployment_scrubs_auth_headers_and_structured_credentials(self):
        from app.main import build_deployment_archive, Project
        payload = self.project()
        config = payload['resources'][0]['config']
        config.update(headers={'Authorization': 'Bearer private-marker', 'X-API-Key': 'private-marker',
                               'Accept': 'application/json'},
                      customHeaders=[{'headerName': 'Proxy-Authorization', 'headerValue': 'private-marker'},
                                     {'name': 'x-api-key', 'value': 'private-marker'}],
                      serviceAccountJson={'client_email': 'private-marker'},
                      password='${properties.password}private-marker', oauthClientSecret='${properties.auth}')
        project = Project.model_validate(payload)
        for archive in ('mpkg', 'python-engine', 'ear', 'zip', 'tar.gz'):
            with self.subTest(archive=archive):
                data, _, _, manifest = build_deployment_archive(project, 'on-prem', ['dev', 'qa'], None, archive, set())
                if archive == 'tar.gz':
                    with tarfile.open(fileobj=io.BytesIO(data)) as bundle:
                        contents = b'\n'.join(bundle.extractfile(m).read() for m in bundle if m.isfile())
                else:
                    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
                        contents = b'\n'.join(bundle.read(name) for name in bundle.namelist())
                self.assertNotIn(b'private-marker', contents)
                self.assertIn(b'application/json', contents)
                self.assertIn(b'${properties.auth}', contents)
                for required in manifest['secretKeysByEnvironment'].values():
                    for field in ('headers.Authorization', 'headers.X-API-Key', 'customHeaders[0].headerValue',
                                  'customHeaders[1].value', 'serviceAccountJson', 'password'):
                        self.assertIn('resources.k1.config.' + field, required)

    def test_same_schema_name_across_packages_round_trips(self):
        from app.main import Project, build_deployment_archive
        from app.project_import import read_project_source
        data = self.project()
        data['schemas'] = [dict(id=folder, name='Order.json', package_path=folder,
                                content=json.dumps({'folder':folder})) for folder in ('In', 'Out')]
        project = Project.model_validate(data)
        with patch('app.main.get_project', return_value=project):
            response = self.client.get('/api/projects/task-runtime-test/export')
        self.assertEqual(response.status_code, 200)
        for fmt in ('workspace','mpkg','zip','ear'):
            raw = response.content if fmt == 'workspace' else build_deployment_archive(
                project, 'on-prem', ['local'], None, fmt, set())[0]
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                names = archive.namelist()
                self.assertEqual(len(names), len({name.casefold() for name in names}))
                prefix = '' if fmt == 'workspace' else 'application/'
                for folder in ('In', 'Out'):
                    self.assertEqual(json.loads(archive.read(f'{prefix}schemas/{folder}/Order.json')), {'folder':folder})
            restored = Project.model_validate_json(read_project_source(raw)[0])
            self.assertEqual(restored.schemas, project.schemas)

    def test_portable_import_and_duplicate_id_guards(self):
        from app.main import Project, build_deployment_archive, HTTPException
        from app.project_import import read_project_source
        for conflict in ('PROJECT.json','project.json/file.json'):
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr('manifest.json', '{"format":"mina-project"}')
                archive.writestr('project.json', '{}')
                archive.writestr(conflict, '{}')
            with self.assertRaisesRegex(ValueError, 'Conflicting archive path'):
                read_project_source(output.getvalue())
        project = Project.model_validate(self.project())
        project.tasks.append(project.tasks[0].model_copy())
        for fmt in ('mpkg','python-engine'):
            with self.assertRaises(HTTPException) as error:
                build_deployment_archive(project, 'on-prem', ['local'], None, fmt, set())
            self.assertIn('Duplicate task ID', error.exception.detail)

    def test_deep_packaging_closure_and_cycle(self):
        from app.main import Project, packaging_task_ids
        tasks = [dict(id=f't{i}', name=f'Task{i}', kind='subtask' if i else 'starter',
                      activities=[dict(id='call', name='Call', type='call_task',
                                       config={'taskId':f't{i+1}' if i < 1499 else 't1'})]) for i in range(1500)]
        project = Project(id='deep', name='Deep', tasks=tasks)
        roots, included = packaging_task_ids(project, None, None)
        self.assertEqual(roots, ['t0'])
        self.assertEqual(included, [t.id for t in project.tasks])

    def test_package_rejects_ambiguous_paths_and_permits_nested_schemas(self):
        from app.main import build_deployment_archive, Project, HTTPException
        payload = self.project()
        payload['schemas'] = [dict(id='s1', name='orders/item.xsd', content='sample')]
        project = Project.model_validate(payload)
        data = build_deployment_archive(project, 'on-prem', ['dev'], None, 'mpkg', set())[0]
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            self.assertEqual(bundle.read('application/schemas/orders/item.xsd'), b'sample')
        for name in ('../item.xsd', 'orders\\item.xsd', 'C:/item.xsd', 'orders//item.xsd'):
            project.schemas[0].name = name
            for archive in ('mpkg', 'tar.gz'):
                with self.subTest(name=name, archive=archive), self.assertRaises(HTTPException) as error:
                    build_deployment_archive(project, 'on-prem', ['dev'], None, archive, set())
                self.assertEqual(error.exception.status_code, 400)

    def test_raw_python_secrets_are_sanitized_and_use_resource_ids(self):
        payload = self.project()
        payload['resources'][0]['config']['password'] = 'private-value'
        self.assertEqual(self.client.post('/api/projects', json=payload).status_code, 200)
        response = self.client.get('/api/projects/task-runtime-test/package?target=on-prem&environment=dev&archive=python')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(b'private-value', response.content)
        with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
            self.assertIn('resources.k1.config.password', manifest['secretKeys'])
            self.assertFalse(any(key.startswith('resources[') for key in manifest['secretKeys']))
        self.client.delete('/api/projects/task-runtime-test')

    def deploy_to_sandbox(self, info=None, refuse=None, **change):
        """Deploy the runtime test project to a Control Plane double; returns the response, the calls and the archive."""
        calls, archives = [], []
        real = httpx.AsyncClient

        def control_plane(request):
            calls.append((request.method, request.url.path, dict(request.headers)))
            if request.method == 'GET':
                return httpx.Response(200, json=info or {'enabled': True, 'name': 'Sandbox', 'target': 'on-prem'})
            if refuse:
                return httpx.Response(refuse[0], json={'detail': refuse[1]})
            start = request.content.index(b'PK\x03\x04')
            archives.append(zipfile.ZipFile(io.BytesIO(request.content[start:request.content.rindex(b'PK\x05\x06') + 22])))
            return httpx.Response(200, json={'packageId': 'app:1', 'replaced': 1, 'deployment': {'id': 'deployment-1', 'state': 'RUNNING'}})

        with patch('app.main.httpx.AsyncClient', lambda **options: real(transport=httpx.MockTransport(control_plane))):
            response = self.client.post('/api/projects/task-runtime-test/package/deploy', json={
                'environment': 'dev', 'starterTaskIds': ['main'], 'controlPlaneUrl': 'https://control.example', **change})
        return response, calls, archives

    def test_retired_python_deploy_uploads_engine_archive(self):
        self.assertEqual(self.client.post('/api/projects', json=self.project()).status_code, 200)
        self.addCleanup(self.client.delete, '/api/projects/task-runtime-test')
        response, _, archives = self.deploy_to_sandbox(archive='python-direct', start=False)
        self.assertEqual(response.status_code, 200, response.text)
        names = archives[0].namelist()
        source = json.loads(archives[0].read('manifest.json'))['pythonSource']
        self.assertEqual((source['entrypoint'], source['mode'], source['defaultEnvironment']), ('application/main.py', 'engine', 'sandbox'))
        self.assertIn('application/engine/runtime.py', names)
        self.assertNotIn('application/project.json', names)

    def test_studio_deploys_to_the_sandbox_without_a_credential(self):
        self.assertEqual(self.client.post('/api/projects', json=self.project()).status_code, 200)
        self.addCleanup(self.client.delete, '/api/projects/task-runtime-test')
        response, calls, archives = self.deploy_to_sandbox(info={'enabled': True, 'name': 'Play area', 'target': 'cloud'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()['sandbox'], response.json()['replaced'], response.json()['deployment']['id']), ('Play area', 1, 'deployment-1'))
        self.assertEqual([call[:2] for call in calls], [('GET', '/api/sandbox'), ('POST', '/api/sandbox/deployments')])
        for _, _, headers in calls:
            self.assertEqual(headers['x-mina-sandbox'], '1')
            self.assertFalse({'authorization', 'x-control-plane-key', 'x-admin-key'} & set(headers))
        manifest = json.loads(archives[0].read('manifest.json'))
        self.assertEqual((manifest.get('environments') or [manifest['environment']], manifest['target'], manifest['starterTaskIds']), (['sandbox'], 'cloud', ['main']))
        self.assertRegex(manifest['version'], r'^\d+\.\d+\.\d+-sandbox\.\d{17}$')
        self.assertIn('deployment/cloud/Dockerfile', archives[0].namelist())
        self.assertEqual(set(json.loads(archives[0].read('application/project.json'))['properties']), {'sandbox'})
        self.assertNotIn('sandbox', self.client.get('/api/projects/task-runtime-test').json()['properties'])

    def test_sandbox_deployment_refusals_are_explained(self):
        project = self.project()
        project['properties']['prod'] = []
        self.assertEqual(self.client.post('/api/projects', json=project).status_code, 200)
        self.addCleanup(self.client.delete, '/api/projects/task-runtime-test')
        for options, code, text in (
                ({'environment': 'prod'}, 403, 'Production values'), ({'environment': 'missing'}, 400, 'environment profiles'),
                ({'info': {'enabled': False, 'detail': 'Turned off by the Admin'}}, 409, 'Turned off by the Admin'),
                ({'info': {'enabled': True, 'problem': 'The machine is paused'}}, 409, 'paused'),
                ({'refuse': (422, 'Required secrets are missing: a')}, 502, 'Required secrets are missing: a')):
            response, calls, _ = self.deploy_to_sandbox(**options)
            self.assertEqual(response.status_code, code, response.text)
            self.assertIn(text, response.json()['detail'])
            self.assertEqual(len(calls), 0 if code in (400, 403) else 2 if 'refuse' in options else 1)

    def test_project_save_removes_retry_from_non_outbound_activities_only(self):
        payload = self.project()
        retry = {'retryEnabled':True, 'retryCount':3, 'retryIntervalSeconds':5, 'logPayload':False}
        activities = payload['tasks'][0]['activities']
        next(item for item in activities if item['id'] == 'p')['config']['advanced'] = dict(retry)
        next(item for item in activities if item['id'] == 'r')['config']['advanced'] = dict(retry)
        saved = self.client.post('/api/projects', json=payload)
        self.assertEqual(saved.status_code, 200, saved.text)
        saved_activities = saved.json()['tasks'][0]['activities']
        publish_advanced = next(item for item in saved_activities if item['id'] == 'p')['config']['advanced']
        receive_advanced = next(item for item in saved_activities if item['id'] == 'r')['config']['advanced']
        self.assertIn('retryEnabled', publish_advanced)
        self.assertNotIn('retryEnabled', receive_advanced)
        self.assertEqual(receive_advanced, {'logPayload':False})
        self.client.delete('/api/projects/task-runtime-test')

    def test_script_transform_transform_executes_selectors_defaults_collections_and_xml(self):
        script = '''%mina 2.0
output application/json
var fallback = "Unknown"
---
{ customer: upper(payload.name default fallback), ids: payload.lines map (line) -> line.id }'''
        response = self.client.post('/api/transform-script/test', json={'script':script, 'input':{'name':'ada','lines':[{'id':1},{'id':2}]}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['output'], {'customer':'ADA','ids':[1,2]})
        xml = self.client.post('/api/transform-script/test', json={'script':'%mina 2.0\noutput application/xml\n---\n{ order: { id: payload.id } }', 'input':{'id':7}})
        self.assertEqual(xml.status_code, 200, xml.text)
        self.assertEqual(xml.json()['output'], '<order><id>7</id></order>')
        metadata = self.client.post('/api/transform-script/test', json={
            'script':'%mina 2.0\noutput application/json\n---\n{ requestId: attributes.requestId, region: vars.region }',
            'input':{}, 'attributes':{'requestId':'req-7'}, 'variables':{'region':'west'}
        })
        self.assertEqual(metadata.status_code, 200, metadata.text)
        self.assertEqual(metadata.json()['output'], {'requestId':'req-7','region':'west'})
        csv_output = self.client.post('/api/transform-script/test', json={
            'script':'%mina 2.0\noutput text/csv\n---\npayload',
            'input':[{'id':1,'name':'Ada'},{'id':2,'name':'Lin'}]
        })
        self.assertEqual(csv_output.status_code, 200, csv_output.text)
        self.assertEqual(csv_output.json()['output'], 'id,name\n1,Ada\n2,Lin\n')

    def test_script_transform_custom_functions_coercions_and_extended_collections(self):
        script = '''%mina 2.0
output application/json
fun normalize(value: String) = upper(trim(value))
---
{
  name: normalize(payload.name),
  id: payload.id as String,
  numeric: payload.id is Number,
  values: payload.groups flatMap (group) -> group.values,
  wildcard: payload.labels.*,
  entries: payload.labels pluck (value, key) -> { name: key, value: value }
}'''
        response = self.client.post('/api/transform-script/test', json={'script': script, 'input': {
            'name': ' ada ', 'id': 7, 'groups': [{'values': [1, 2]}, {'values': [3]}], 'labels': {'a': 'A', 'b': 'B'},
        }})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['output'], {
            'name': 'ADA', 'id': '7', 'numeric': True, 'values': [1, 2, 3], 'wildcard': ['A', 'B'],
            'entries': [{'name': 'a', 'value': 'A'}, {'name': 'b', 'value': 'B'}],
        })

if __name__ == '__main__': unittest.main()
