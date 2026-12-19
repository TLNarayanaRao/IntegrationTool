import base64
import io
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx
from fastapi.testclient import TestClient

from app import integration_libraries as libraries, main
from app.models import Activity, Project, SharedResource
from app.runtime import WorkflowRuntime


def starter(project_id):
    activities = [
        {'id': 'start', 'name': 'Start', 'type': 'start'},
        {'id': 'audit', 'name': 'Audit', 'type': 'call_task', 'config': {
            'operation': 'call', 'taskId': libraries.asset_id('ops', 'write-log'),
            'inputMappings': {'payload.message': 'library regression'},
        }},
        {'id': 'query', 'name': 'Query', 'type': 'jdbc', 'config': {
            'operation': 'query', 'resourceId': libraries.asset_id('connections', 'database'),
            'sql': 'SELECT name FROM environment',
        }},
        {'id': 'end', 'name': 'End', 'type': 'end'},
    ]
    return Project.model_validate({'id': project_id, 'name': project_id, 'tasks': [
        {'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': activities,
         'transitions': [{'id': f'edge-{index}', 'source': left['id'], 'target': right['id']}
                         for index, (left, right) in enumerate(zip(activities, activities[1:]))]},
    ]})


class IntegrationLibraryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.addCleanup(patch.stopall)
        patch('app.store.PROJECTS_DIR', self.root / 'projects').start()
        patch('app.integration_libraries.catalog_location', return_value=self.root / 'catalog').start()
        patch('app.main._write_runtime_logs').start()
        patch('app.main._persist_debug_logs').start()
        patch.dict(os.environ, {libraries.ARCHIVE_KEY_ENV: '', 'MINA_LIBRARY_CONTROL_PLANE_URL': ''}).start()

    def attach(self, client, project, release, alias, **options):
        return client.post('/api/libraries/attach', json={
            'project': project, 'library_id': release.id, 'version': release.version,
            'alias': alias, 'sha256': libraries.digest(release), **options,
        })

    def test_competing_publication_cannot_overwrite_a_committed_release(self):
        original = libraries.sample_libraries()[0].model_copy(update={'id':'concurrent'})
        changed = original.model_copy(update={'name':'Other release'})
        libraries.save_release(original)
        # Simulate another process committing just after the initial read.
        with patch.object(libraries, 'catalog_release', return_value=None):
            with self.assertRaisesRegex(ValueError, 'different content'):
                libraries.save_release(changed)
            self.assertEqual(libraries.save_release(original), original)
        self.assertEqual(libraries.catalog_release(original.id, original.version), original)
        self.assertFalse(list(self.root.rglob('*.tmp')))

    def test_mapping_data_is_not_an_asset_selector(self):
        release = libraries.sample_libraries()[0]
        project = Project(id='client', name='Client')
        pin = libraries.LibraryPin(alias='ops', library=release.model_dump(), sha256=libraries.digest(release))
        project = libraries.pinned_project(project, [pin])
        target = next(t for t in project.tasks if t.id == libraries.asset_id('ops', 'write-log'))
        mappings = {'taskId':target.name, 'payload.taskId':target.name, 'payload':{'taskId':target.name},
                    'payload.resourceId':'mina-library-external--business-key'}
        config = project.tasks[0].activities[-1].config
        config['inputMappings'] = json.loads(json.dumps(mappings))
        call = Activity(id='call', name='Call', type='call_task', config={'taskId':target.name})
        project.tasks[0].activities.insert(1, call)
        libraries.validate_project_references(project)
        self.assertEqual(call.config['taskId'], target.id)
        self.assertEqual(config['inputMappings'], mappings)

    def test_library_rewrites_expressions_but_preserves_business_ids(self):
        source = Project(id='source', name='Source', resources=[
            dict(id=key, name=key, type='jdbc', config={}) for key in ('db', 'unrelated')])
        source.tasks[0].activities[-1].config['inputMappings'] = {
            'result.resourceId':'db', 'result.connectionId':'unrelated', 'result.taskId':'main',
            'result.tenant':'${properties.tenant}'}
        release = libraries.publish(source, 'lib', 'Lib', '1.0.0', '', {'tasks':['main'], 'resources':['db']})
        self.assertEqual([r.id for r in release.resources], ['db'])
        pin = libraries.LibraryPin(alias='ops', library=release.model_dump(), sha256=libraries.digest(release))
        project = libraries.pinned_project(Project(id='consumer', name='Consumer'), [pin])
        target = libraries.asset_id('ops', 'main')
        caller = project.tasks[0].activities[0]
        caller.type = 'call_task'
        caller.config = {'taskId':target, 'dynamicTaskId':'${properties.route}'}
        project.properties['qa'].append(libraries.EnvironmentProperty(key='route', value='other'))
        project.tasks.append(project.tasks[0].model_copy(update={'id':'other', 'name':'Other', 'activities':[], 'transitions':[]}))
        self.assertEqual(libraries.unbound_settings(project, 'local', 'main'), ['library.ops.tenant'])
        self.assertEqual(libraries.unbound_settings(project, 'qa', 'main'), [])
        config = next(t for t in project.tasks if t.id == target).activities[-1].config
        self.assertEqual(config['inputMappings'], {
            'result.resourceId':'db', 'result.connectionId':'unrelated', 'result.taskId':'main',
            'result.tenant':'${properties.library.ops.tenant}'})

    def test_private_subtask_can_only_be_republished_through_its_public_entry(self):
        source = Project(id='author', name='Author', tasks=[
            dict(id='entry', name='Entry', kind='subtask', activities=[
                dict(id='invoke', name='Invoke', type='call_task', config={'taskId':'helper'})]),
            dict(id='helper', name='Helper', kind='subtask')])
        release = libraries.publish(source, 'common', 'Common', '1.0.0', '', {'tasks':['entry']})
        pin = libraries.LibraryPin(alias='common', library=release.model_dump(), sha256=libraries.digest(release))
        consumer = libraries.pinned_project(Project(id='client', name='Client'), [pin])
        call = Activity(id='call', type='call_task', name='Call', config={'taskId':'Entry'})
        consumer.tasks[0].activities.append(call)
        public = libraries.publish(consumer, 'wrapper', 'Wrapper', '1.0.0', '', {'tasks':['main']})
        self.assertEqual(len(public.tasks), 3)
        for reference in ('Helper', libraries.asset_id('common', 'helper')):
            call.config['taskId'] = reference
            with self.assertRaisesRegex(ValueError, 'unknown Sub Task'):
                libraries.publish(consumer, 'wrapper', 'Wrapper', '1.0.0', '', {'tasks':['main']})

    def test_static_connection_cannot_fall_through_to_consumer(self):
        project = Project(id='source', name='Source', tasks=[
            dict(id='read', name='Read', kind='subtask', activities=[
                dict(id='query', name='Query', type='jdbc', config={'operation':'query','resourceId':'db'})])])
        def publish():
            return libraries.publish(project, 'orders', 'Orders', '1.0.0', '', {'tasks':['read']})
        with self.assertRaisesRegex(ValueError, 'Read / Query.*missing library connection: db'):
            publish()
        project.resources.append(SharedResource(id='db', type='jdbc', name='DB'))
        release = publish()
        self.assertEqual([r.id for r in release.resources], ['db'])
        pin = libraries.LibraryPin(alias='orders', library=release.model_dump(), sha256=libraries.digest(release))
        consumer = libraries.pinned_project(Project(id='client', name='Client', resources=[
            dict(id='db', type='jdbc', name='Other')]), [pin])
        task = next(t for t in consumer.tasks if t.library_origin)
        self.assertEqual(task.activities[0].config['resourceId'], libraries.asset_id('orders', 'db'))
        project.tasks[0].activities[0].config['resourceId'] = '${properties.selected}'
        self.assertEqual(publish().settings[0].key, 'selected')

    def test_catalog_isolates_corrupt_and_misfiled_releases(self):
        release = libraries.sample_libraries()[0].model_copy(update={'id': 'good'})
        libraries.save_release(release)
        directory = self.root / 'catalog' / 'bad'
        directory.mkdir()
        (directory / '1.0.0.json').write_text('broken')
        (directory / '1.1.0.json').write_text(release.model_dump_json())
        with self.assertLogs('app.integration_libraries', 'WARNING'):
            self.assertEqual([item.id for item in libraries.catalog()].count('good'), 1)
            self.assertIsNone(libraries.catalog_release('bad', '1.1.0'))
            with self.assertRaisesRegex(ValueError, 'unreadable'):
                libraries.save_release(release.model_copy(update={'id': 'bad'}))
        self.assertEqual((directory / '1.0.0.json').read_text(), 'broken')

    def test_library_function_id_cannot_shadow_a_local_function(self):
        release = libraries.LibraryRelease(id='lib', name='Lib', version='1.0.0',
            exports={'resources':['db']}, resources=[dict(id='db', type='jdbc', name='Database')],
            custom_functions=[dict(id='internal', name='helper', expression='1')])
        pin = libraries.LibraryPin(alias='shared', library=release.model_dump(), sha256=libraries.digest(release))
        first = libraries.pinned_project(Project(id='one', name='One'), [pin])
        function_id = first.custom_functions[0].id
        other = Project(id='two', name='Two', custom_functions=[
            dict(id=function_id, name='different', expression='2')])
        with self.assertRaisesRegex(ValueError, 'existing function identifier'):
            libraries.pinned_project(other, [pin])
        self.assertEqual(other.custom_functions[0].expression, '2')

    def test_last_pin_removal_clears_private_functions_and_optional_bindings(self):
        release = libraries.LibraryRelease(id='db', name='DB', version='1.0.0',
            exports={'resources': ['db']}, resources=[{'id':'db','type':'jdbc','name':'Database'}],
            settings=[{'key': 'url'}], properties={'local': {'url': 'demo.db'}},
            custom_functions=[{'id': 'f', 'name': 'hidden', 'expression': '"private body"'}])
        libraries.save_release(release)
        owner = Project(id='user', name='User', properties={'local': [
            {'key': 'library.sql.unrelated', 'value': 'keep'}]})
        with TestClient(main.app) as client:
            view = self.attach(client, owner.model_dump(), release, 'sql').json()['project']
            self.assertNotIn('private body', str(view))
            for clear in (True, False):
                result = client.post('/api/libraries/remove', json={
                    'project': view, 'alias': 'sql', 'clear_bindings': clear})
                self.assertEqual(result.status_code, 200, result.text)
                updated = result.json()
                self.assertFalse(updated['custom_functions'])
                self.assertFalse(updated.get('library_lookup_tables'))
                for props in updated['properties'].values():
                    self.assertEqual(any(row['key'] == 'library.sql.url' for row in props), not clear)
                self.assertIn('library.sql.unrelated', {row['key'] for row in updated['properties']['local']})
            view['tasks'][0]['activities'][-1]['config'] = {'inputMappings': {'result': '${properties.library.sql.url}'}}
            self.assertEqual(client.post('/api/libraries/remove', json={
                'project': view, 'alias': 'sql', 'clear_bindings': True}).status_code, 400)
            self.assertEqual(client.post('/api/libraries/remove', json={
                'project': view, 'alias': 'missing'}).status_code, 404)

    def test_table_data_never_published_or_imported(self):
        owner = Project(id='owner', name='Owner', lookup_tables={'Codes': {'*': {'x': 'PRIVATE_ROW'}}})
        with self.assertRaisesRegex(ValueError, 'belong to projects'):
            libraries.publish(owner, 'codes', 'Codes', '1.0.0', '', {'lookup_tables': ['Codes']})
        owner.tasks[0].activities[-1].config = {'lookupTables': {'Codes': {'x':'PRIVATE_ROW'}}}
        with self.assertRaisesRegex(ValueError, 'Move the activity tables'):
            libraries.publish(owner, 'codes', 'Codes', '1.0.0', '', {'tasks':[owner.tasks[0].id]})
        raw = libraries.sample_libraries()[0].model_dump()
        raw['lookup_tables'] = owner.lookup_tables
        raw['exports']['lookup_tables'] = ['Codes']
        import hashlib
        payload = libraries.canonical(raw)
        checksum = hashlib.sha256(payload).hexdigest()
        buf = io.BytesIO()
        with ZipFile(buf, 'w') as bundle:
            bundle.writestr('library.json', payload)
            bundle.writestr('manifest.json', json.dumps({'format':libraries.FORMAT, 'formatVersion':1, 'sha256':checksum}))
        with TestClient(main.app) as client:
            response = client.post('/api/libraries/install', files={'file':('old.mlib', buf.getvalue())})
            self.assertEqual(response.status_code, 400)
            self.assertIn('belong to projects', response.text)
        # An already saved pin remains verifiable but cannot supply table data.
        project = Project(id='saved', name='Saved', libraries=[{'alias':'old','sha256':checksum,'library':raw}])
        self.assertTrue(libraries.studio_project(project)['libraries'][0]['requires_republish'])
        self.assertNotIn('requires_republish', libraries.studio_project(project, workspace=True)['libraries'][0])
        self.assertFalse(project.lookup_tables)
        self.assertFalse(WorkflowRuntime.lookup_scope({'project':project}))
        with self.assertRaisesRegex(ValueError, 'belong to projects'):
            libraries.archive_bytes(libraries.saved_release(project.libraries[0]))

    def test_shared_variable_protects_schema_from_removal(self):
        release = libraries.sample_libraries()[0]
        with TestClient(main.app) as client:
            view = self.attach(client, Project(id='app', name='App').model_dump(), release, 'ops').json()['project']
            view['shared_variables'] = [{'name': 'fault', 'id': 'fault', 'schema_id': view['schemas'][0]['id']}]
            response = client.post('/api/libraries/remove', json={'project': view, 'alias': 'ops'})
            self.assertEqual(response.status_code, 400)
            self.assertIn('unavailable library asset', response.text)

    def test_nested_default_credential_and_invalid_transition(self):
        release = libraries.sample_libraries()[1].model_dump()
        release['properties'] = {'local': {'database-path': {'rows': [{'url': 'https://example.org?token=private'}]}}}
        with self.assertRaisesRegex(ValueError, 'Credentials'):
            libraries.LibraryRelease.model_validate(release)
        raw = libraries.sample_libraries()[0].model_dump()
        raw['tasks'][0]['transitions'][0]['target'] = 'missing'
        with self.assertRaisesRegex(ValueError, 'missing activity'):
            libraries.LibraryRelease.model_validate(raw)

    def test_local_defaults_roundtrip_and_consumer_overrides(self):
        source = Project(id='author', name='Author', active_environment='qa', properties={
            'local': [{'key': 'url', 'value': 'local.db'}, {'key': 'extra', 'data_type': 'json', 'value': {'items': []}},
                      {'key': 'count', 'data_type': 'integer', 'value': 0},
                      {'key': 'enabled', 'data_type': 'boolean', 'value': False},
                      {'key': 'credential', 'value': 'must-stay-private'},
                      {'key': 'unused', 'value': 'not-exported'}],
            'qa': [{'key': 'url', 'value': 'qa.db'}],
        }, resources=[{'id': 'db', 'name': 'DB', 'type': 'jdbc', 'config': {
            'url': '${properties.url}', 'password': '${properties.credential}', 'driver': 'sqlite'}}])
        release = libraries.publish(source, 'database', 'Database', '1.0.0', '', {'resources': ['db']},
                                    extra_settings=['extra', 'enabled', 'count'])
        release = libraries.read_archive(libraries.archive_bytes(release))
        self.assertEqual(release.properties, {'local': {
            'url': 'local.db', 'count': 0, 'enabled': False, 'extra': {'items': []}}})
        for excluded in ('qa.db', 'must-stay-private', 'not-exported'):
            self.assertNotIn(excluded, release.model_dump_json())
        libraries.save_release(release)
        consumer = Project(id='client', name='Client', properties={
            'qa': [{'key': 'library.sql.url', 'value': 'override.db'}], 'custom': []})
        with TestClient(main.app) as client:
            response = self.attach(client, consumer.model_dump(), release, 'sql')
            self.assertEqual(response.status_code, 200, response.text)
            view = response.json()['project']
            self.assertEqual(view['resources'][0]['library_origin']['alias'], 'sql')
            self.assertTrue(view['resources'][0]['library_origin']['public'])
            defaults = {p['key']: p['value'] for p in view['libraries'][0]['profile_defaults']}
            self.assertEqual(defaults['library.sql.url'], 'local.db')
            self.assertEqual(defaults['library.sql.credential'], '')
            for name, items in view['properties'].items():
                props = {p['key']: p['value'] for p in items}
                self.assertEqual(props['library.sql.url'], 'override.db' if name == 'qa' else 'local.db')
                self.assertEqual(props['library.sql.credential'], '')
                self.assertIs(props['library.sql.enabled'], False)
                self.assertEqual(props['library.sql.count'], 0)
            release.version = '1.1.0'
            release.properties['local']['url'] = 'new.db'
            libraries.save_release(release)
            upgraded = self.attach(client, view, release, 'sql').json()['project']
            self.assertEqual(upgraded['properties'], view['properties'])
            self.assertEqual(len(upgraded['resources']), 1)
            reopened = libraries.studio_project_input(upgraded)
            self.assertEqual(len(reopened.resources), 1)
            self.assertEqual(reopened.resources[0].config['url'], '${properties.library.sql.url}')

    def test_existing_password_cannot_be_downgraded_by_a_library(self):
        release = libraries.sample_libraries()[1]
        libraries.save_release(release)
        consumer = Project(id='guard', name='Guard', properties={'local': [
            {'key': 'library.db.database-path', 'data_type': 'password', 'value': 'private'}]})
        with TestClient(main.app) as client:
            result = self.attach(client, consumer.model_dump(), release, 'db')
            self.assertEqual(result.status_code, 400)
            self.assertIn('Clear the password binding', result.text)
            self.assertNotIn('private', result.text)

    def test_library_rejects_secret_defaults_and_additional_profiles(self):
        raw = libraries.sample_libraries()[1].model_dump()
        self.assertNotIn('properties', raw)
        for default in ({'qa': {}}, {'local': {'undeclared': 1}},
                        {'local': {'database-path': 'https://name:pass@example.org'}},
                        {'local': {'database-path': 'https://example.org?token=private'}}):
            with self.assertRaises(ValueError):
                libraries.LibraryRelease.model_validate({**raw, 'properties': default})

    def test_studio_rejects_production_execution(self):
        project = starter('guard')
        with TestClient(main.app) as client, patch('app.main.get_project', return_value=project):
            for route in ('run', 'debug', 'mypyunit'):
                for environment in ('production', 'Prod', ' PRODUCTION '):
                    result = client.post(f'/api/projects/guard/{route}', json={'environment': environment, 'task_id': 'main'})
                    self.assertEqual(result.status_code, 403, result.text)

    def test_reuse_two_projects_in_studio_run_debug_and_all_deployment_archives(self):
        operations, connections = libraries.sample_libraries()
        with TestClient(main.app) as client:
            self.assertEqual({entry['id'] for entry in client.get('/api/libraries').json()}, {operations.id, connections.id})
            for name in ('library-app-a', 'library-app-b'):
                with self.subTest(project=name):
                    path = self.root / f'{name}.sqlite'
                    with closing(sqlite3.connect(path)) as db:
                        db.execute('CREATE TABLE environment (name TEXT)')
                        db.execute('INSERT INTO environment VALUES (?)', (name,))
                        db.commit()
                    model = starter(name)
                    # Attach both pins before writing the references to the project.
                    draft = model.model_dump()
                    draft['tasks'][0]['activities'][1]['config'].pop('taskId')
                    draft['tasks'][0]['activities'][2]['config'].pop('resourceId')
                    for release, alias in ((operations, 'ops'), (connections, 'connections')):
                        response = self.attach(client, draft, release, alias)
                        self.assertEqual(response.status_code, 200, response.text)
                        draft = response.json()['project']
                    draft['tasks'][0]['activities'] = model.model_dump()['tasks'][0]['activities']
                    local = draft['properties']['local']
                    if name == 'library-app-b':
                        config = draft['tasks'][0]['activities'][1]['config']
                        config.pop('taskId')
                        config['dynamicTaskId'] = '${properties.routing.task}'
                        local.append({'key': 'routing.task', 'value': 'WriteLog'})
                    binding = next(row for row in local if row['key'] == 'library.connections.database-path')
                    binding['value'] = str(path)
                    response = client.post('/api/projects', json=draft)
                    self.assertEqual(response.status_code, 200, response.text)
                    saved = client.get(f'/api/projects/{name}').json()
                    self.assertEqual({pin['sha256'] for pin in saved['libraries']}, {libraries.digest(operations), libraries.digest(connections)})
                    self.assertTrue(any(task.get('library_origin', {}).get('alias') == 'ops' for task in saved['tasks'] if task.get('library_origin')))
                    public_task = next(task for task in saved['tasks'] if task['id'] == libraries.asset_id('ops', 'write-log'))
                    self.assertEqual(public_task['activities'], [])
                    self.assertTrue(public_task['library_contract']['input'])
                    self.assertTrue(all('tasks' not in pin['library'] for pin in saved['libraries']))
                    denied = client.post(f'/api/projects/{name}/debug', json={'task_id': public_task['id'], 'pause_at_entry': True})
                    self.assertEqual(denied.status_code, 400, denied.text)
                    run = client.post(f'/api/projects/{name}/run', json={'task_id': 'main'})
                    self.assertEqual(run.status_code, 200, run.text)
                    self.assertEqual(run.json()['status'], 'completed', run.text)
                    self.assertIn(name, str(run.json()['output']))
                    self.assertTrue(all(row.get('taskId') != public_task['id'] for row in run.json()['logs']))
                    with patch('app.main.get_project', side_effect=AssertionError('polling deserialized the project')):
                        monitor = client.get(f'/api/projects/{name}/runtime-state')
                    self.assertEqual(monitor.status_code, 200, monitor.text)
                    self.assertNotIn('activities', monitor.json()['taskOutputs'][public_task['id']])
                    debug = client.post(f'/api/projects/{name}/debug', json={'task_id': 'main', 'pause_at_entry': True}).json()
                    url = f"/api/debug/{debug['sessionId']}/action"
                    client.post(url, json={'action': 'step_over'})
                    stepped = client.post(url, json={'action': 'step_in'}).json()
                    self.assertEqual(stepped['currentTaskId'], 'main')
                    self.assertEqual(stepped['currentActivityId'], 'query')
                    self.assertEqual(stepped['activityOutputs']['audit']['calledTaskId'], public_task['id'])
                    done = client.post(f"/api/debug/{debug['sessionId']}/action", json={'action': 'continue'})
                    self.assertEqual(done.json()['status'], 'completed', done.text)
                    self.assertIn(name, str(done.json()['output']))
                    self.assertTrue(all(row.get('taskId') != public_task['id'] for row in done.json()['logs']))
                    trace = client.get(f"/api/debug/{debug['sessionId']}/trace", params={'download': True})
                    self.assertNotIn(public_task['id'], trace.text)
                    for archive in ('mpkg', 'python-direct', 'python-engine'):
                        response = client.get(f'/api/projects/{name}/package', params={
                            'archive': archive, 'starters': 'main', 'environment': 'local',
                        })
                        self.assertEqual(response.status_code, 200, response.text)
                        self.check_runtime_package(response.content, archive, name)

    def test_deployment_reimport_restores_pins_after_studio_save_and_reexport(self):
        project = starter('reimport')
        pins = [libraries.LibraryPin(alias=alias, library=release.model_dump(), sha256=libraries.digest(release))
                for alias, release in zip(('ops','connections'), libraries.sample_libraries())]
        project = libraries.pinned_project(project, pins)
        database = self.root / 'qa.sqlite'
        with closing(sqlite3.connect(database)) as db:
            db.execute('CREATE TABLE environment (name TEXT)')
            db.execute("INSERT INTO environment VALUES ('qa-result')")
            db.commit()
        next(row for row in project.properties['qa'] if row.key == 'library.connections.database-path').value = str(database)
        archive = main.build_deployment_archive(project, 'on-prem', ['qa'], ['main'], 'mpkg', set())[0]
        url = '/api/projects/reimport'
        with TestClient(main.app) as client:
            response = client.post('/api/projects/import', files={'file':('reimport.mpkg',archive)})
            self.assertEqual(response.status_code, 200, response.text)
            draft = response.json()
            self.assertEqual(draft['active_environment'], 'qa')
            self.assertEqual([p['sha256'] for p in draft['libraries']], [p.sha256 for p in pins])
            self.assertFalse(any(t['activities'] for t in draft['tasks'] if t.get('library_origin')))
            self.assertEqual(client.put(url,json=draft).status_code, 200)
            workspace = client.get(url+'/export')
            self.assertEqual(workspace.status_code, 200)
            with ZipFile(io.BytesIO(workspace.content)) as bundle:
                self.assertEqual(len(json.loads(bundle.read('project.json'))['libraries']), 2)
                self.assertFalse(any('mina-library-' in name for name in bundle.namelist()))
            saved = client.get(url).json()
            for mutation in ('checksum', 'missing'):
                invalid = io.BytesIO()
                with ZipFile(io.BytesIO(archive)) as source, ZipFile(invalid, 'w') as out:
                    manifest = json.loads(source.read('manifest.json'))
                    if mutation == 'checksum':
                        manifest['libraries'][0]['sha256'] = '0' * 64
                    else:
                        manifest['libraries'].clear()
                    for name in source.namelist():
                        out.writestr(name, json.dumps(manifest) if name == 'manifest.json' else source.read(name))
                rejected = client.post('/api/projects/import', files={'file': ('bad.mpkg', invalid.getvalue())})
                self.assertEqual(rejected.status_code, 400)
                self.assertIn('library reference mismatch', rejected.text)
                self.assertEqual(client.get(url).json(), saved)
            launch = {'task_id':'main', 'environment':'qa'}
            run = client.post(url+'/run',json=launch).json()
            self.assertEqual(run['status'], 'completed', run)
            self.assertIn('qa-result',str(run['output']))
            session = client.post(url+'/debug',json={**launch,'pause_at_entry':True}).json()
            debug = client.post('/api/debug/'+session['sessionId']+'/action',json={'action':'continue'}).json()
            self.assertEqual(debug['status'],'completed',debug)
            self.assertEqual(debug['output'],run['output'])
            for fmt in ('mpkg', 'python-engine'):
                package = client.get(url+'/package', params={'archive':fmt,'environment':'qa','starters':'main'})
                self.assertEqual(package.status_code,200)
                with ZipFile(io.BytesIO(package.content)) as bundle:
                    self.assertEqual(len(json.loads(bundle.read('manifest.json'))['libraries']), 2)

                if fmt == 'python-engine':
                    self.check_runtime_package(package.content, fmt, 'qa-result', 'qa')

    def check_runtime_package(self, data, kind, expected, environment='local'):
        with ZipFile(io.BytesIO(data)) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual({item['id'] for item in manifest['libraries']}, {'operations', 'enterprise-connections'})
            folder = self.root / expected / kind
            archive.extractall(folder)
            if kind == 'mpkg':
                script = """
import asyncio, json
from pathlib import Path
from run_deployment import load_project
from app.runtime import WorkflowRuntime
project = load_project(Path('application'))
assert not project.libraries
resources = {item.id: item for item in project.resources}
props = {item.key: item.value for item in project.properties['local']}
result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, resources, props, project=project))
assert result.status == 'completed', result.logs
print(json.dumps(result.output))
"""
            else:
                script = """
import asyncio, json, sys
from application.main import run_task
print(json.dumps(asyncio.run(run_task('main', {}, sys.argv[1]))))
"""
            result = subprocess.run([sys.executable, '-c', script, environment], cwd=folder, env=os.environ,
                                    capture_output=True, text=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(expected, result.stdout)

    def test_author_can_publish_export_and_install_immutable_library(self):
        sample = libraries.sample_libraries()[0]
        authored = Project(id='author', name='Author', tasks=sample.tasks)
        request = {'project': authored.model_dump(), 'id': 'team-operations', 'name': 'Team Operations',
                   'version': '1.0.0', 'exports': {'tasks': ['write-log']}}
        with TestClient(main.app) as client:
            created = client.post('/api/libraries/publish', json=request)
            self.assertEqual(created.status_code, 200, created.text)
            exported = client.get('/api/libraries/team-operations/1.0.0/archive')
            self.assertEqual(exported.status_code, 200, exported.text)
            self.assertIn('.mlib', exported.headers['content-disposition'])
            with patch('app.integration_libraries.catalog_location', return_value=self.root / 'other-catalog'):
                installed = client.post('/api/libraries/install', files={'file': ('team.mlib', exported.content, 'application/zip')})
                self.assertEqual(installed.status_code, 200, installed.text)
                self.assertEqual(installed.json()['sha256'], created.json()['sha256'])
            rejected = client.post('/api/libraries/publish', json={**request, 'description': 'different bytes'})
            self.assertEqual(rejected.status_code, 400, rejected.text)

    def test_upgrade_preview_and_pin_isolation(self):
        release = libraries.sample_libraries()[0]
        revised = release.model_copy(deep=True)
        revised.version = '2.0.0'
        revised.tasks[0].output_schema = {'type': 'string'}
        libraries.save_release(revised)
        with TestClient(main.app) as client:
            first = self.attach(client, Project(id='one', name='One').model_dump(), release, 'ops').json()['project']
            second = self.attach(client, Project(id='two', name='Two').model_dump(), release, 'ops').json()['project']
            preview = self.attach(client, first, revised, 'ops', preview=True).json()
            self.assertIn('changed', preview['breakingChanges'][0])
            self.assertEqual(self.attach(client, first, revised, 'ops').status_code, 409)
            upgraded = self.attach(client, first, revised, 'ops', allow_breaking=True).json()['project']
            self.assertEqual(upgraded['libraries'][0]['library']['version'], '2.0.0')
            self.assertEqual(second['libraries'][0]['library']['version'], '1.0.0')
            self.assertEqual({item['id'] for item in first['tasks']}, {item['id'] for item in upgraded['tasks']})
            restored = self.attach(client, upgraded, release, 'ops', allow_breaking=True).json()['project']
            self.assertEqual(restored['libraries'][0]['sha256'], libraries.digest(release))

    def test_library_resolves_each_call_once_without_changing_source(self):
        project = Project(id='calls', name='Calls', tasks=[
            dict(id='parent', name='Parent', kind='subtask', activities=[
                dict(id='call', name='Call', type='call_task', config={'taskId':'Child', 'dynamicTaskId':'second'})]),
            dict(id='first', name='Child', kind='subtask'),
            dict(id='second', name='Alternate', kind='subtask')])
        with patch.object(libraries, 'find_subtask', wraps=libraries.find_subtask) as resolve:
            release = libraries.publish(project, 'calls', 'Calls', '1.0.0', '', {'tasks':['parent']})
            self.assertEqual(resolve.call_count, 2)
        imported = libraries.read_archive(libraries.archive_bytes(release))
        self.assertEqual({task.id for task in imported.tasks}, {'first','second','parent'})
        config = next(t for t in imported.tasks if t.id == 'parent').activities[0].config
        self.assertEqual(config, {'taskId':'first', 'dynamicTaskId':'second'})
        self.assertEqual(project.tasks[0].activities[0].config['taskId'], 'Child')
        project.tasks.append(project.tasks[0].model_copy(update={'id':'PARENT'}))
        with self.assertRaisesRegex(ValueError, 'Duplicate identifiers'):
            libraries.publish(project, 'calls', 'Calls', '1.0.0', '', {'tasks':['parent']})

    def test_library_reference_validation_indexes_calls_and_skips_empty_targets(self):
        project = Project(id='calls', name='Calls', tasks=[
            dict(id='parent', name='Parent', kind='starter', activities=[
                dict(id=f'c{i}', name=f'Call{i}', type='call_task',
                     config={'taskId':'first', 'dynamicTaskId':''}) for i in range(100)]),
            dict(id='first', name='Child', kind='subtask')])
        with patch.object(libraries, 'find_subtask', wraps=libraries.find_subtask) as resolve:
            libraries.validate_project_references(project)
            self.assertLessEqual(resolve.call_count, 2)
            self.assertTrue(all(call.kwargs.get('by_id') for call in resolve.call_args_list))

    def test_library_dependency_does_not_choose_last_duplicate_source_path(self):
        project = Project(id='contracts', name='Contracts', schemas=[
            dict(id='root', name='root.json', content='{"$ref":"types/base.json#/item"}'),
            dict(id='a', name='a.json', source_path='types/base.json', content='{}'),
            dict(id='b', name='b.json', source_path='types/base.json', content='{}')])
        with self.assertRaisesRegex(ValueError, 'Ambiguous library schema path'):
            libraries.publish(project, 'contracts', 'Contracts', '1.0.0', '', {'schemas':['root']})

    def test_publish_includes_referenced_schemas_and_omits_unrelated_assets(self):
        prefix = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
        project = Project.model_validate({'id': 'schemas', 'name': 'Schemas', 'schemas': [
            {'id': 'root', 'name': 'Root.xsd', 'source_path': 'contracts/Root.xsd',
             'content': prefix + '<xs:include schemaLocation="../types/Base.xsd"/></xs:schema>'},
            {'id': 'base', 'name': 'Base.xsd', 'source_path': 'types/Base.xsd', 'content': prefix + '</xs:schema>'},
            {'id': 'unrelated', 'name': 'Unrelated.xsd', 'content': prefix + '</xs:schema>'},
        ]})
        release = libraries.publish(project, 'contracts', 'Contracts', '1.0.0', '', {'schemas': ['root']})
        self.assertEqual({asset.id for asset in release.schemas}, {'root', 'base'})
        self.assertEqual(release.exports['schemas'], ['root'])
        revised = release.model_copy(deep=True)
        next(asset for asset in revised.schemas if asset.id == 'base').content = (
            prefix + '<xs:element name="Field" type="xs:string"/></xs:schema>')
        self.assertTrue(any('Root.xsd' in change for change in libraries.broken_exports(release, revised)))

    def test_workspace_pin_can_export_without_the_original_catalog(self):
        release = libraries.sample_libraries()[0].model_copy(update={'id': 'portable'})
        libraries.save_release(release)
        item = Project(id='portable-app', name='Portable')
        with TestClient(main.app) as client:
            installed = self.attach(client, item.model_dump(), release, 'portable')
            self.assertEqual(installed.status_code, 200, installed.text)
            saved = client.post('/api/projects', json=installed.json()['project'])
            self.assertEqual(saved.status_code, 200, saved.text)
            workspace = client.get('/api/projects/portable-app/export')
            self.assertEqual(workspace.status_code, 200, workspace.text)
            legacy = main.get_project('portable-app').model_dump_json().encode()
            with ZipFile(io.BytesIO(workspace.content)) as archive:
                descriptor = json.loads(archive.read('project.json'))
                self.assertNotIn('tasks', descriptor['libraries'][0]['library'])
                self.assertTrue(all('mina-library-' not in name for name in archive.namelist()))
            with patch('app.integration_libraries.catalog_location', return_value=self.root / 'clean-catalog'):
                self.assertEqual(client.get('/api/libraries/portable/1.0.0/archive').status_code, 404)
                with patch('app.store.PROJECTS_DIR', self.root / 'clean-projects'):
                    missing = client.post('/api/projects/import', files={'file': ('portable.mpackage', workspace.content)})
                    self.assertEqual(missing.status_code, 400)
                    self.assertIn('pinned checksum', missing.text)
                    inherited = client.post('/api/projects/import', files={'file': ('legacy.json', legacy)})
                    self.assertEqual(inherited.status_code, 200, inherited.text)
                    self.assertNotIn('tasks', inherited.json()['libraries'][0]['library'])
                    libraries.save_release(release)
                    # The project already exists from the legacy import; replacing it needs confirmation.
                    self.assertEqual(client.post('/api/projects/import', files={'file': ('portable.mpackage', workspace.content)}).json()['detail']['code'], 'project_exists')
                    recovered = client.post('/api/projects/import', data={'overwrite': 'true'},
                                            files={'file': ('portable.mpackage', workspace.content)})
                    self.assertEqual(recovered.status_code, 200, recovered.text)
                    # Restore the empty catalog to exercise pin export from the backend's saved project.
                    with patch('app.integration_libraries.catalog_location', return_value=self.root / 'empty-catalog'):
                        self.assertEqual(client.get('/api/libraries/portable/1.0.0/archive').status_code, 404)
                        pin = {**recovered.json()['libraries'][0], 'project_id': 'portable-app'}
                        archive = client.post('/api/libraries/pin/archive', json=pin)
                        self.assertEqual(archive.status_code, 200, archive.text)
                        self.assertEqual(libraries.digest(libraries.read_archive(archive.content)), pin['sha256'])
                        self.assertEqual(client.post('/api/libraries/pin/archive', json={**pin, 'sha256': '0' * 64}).status_code, 400)
                restored = client.post('/api/projects/import', data={'overwrite': 'true'},
                                       files={'file': ('portable.mpackage', workspace.content)})
                self.assertEqual(restored.status_code, 200, restored.text)

    def test_managed_archive_seals_code_and_rejects_missing_or_wrong_key(self):
        from administrator.app.library_catalog import describe
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        release = libraries.sample_libraries()[0]
        legacy = libraries.archive_bytes(release)
        with patch.dict(os.environ, {libraries.ARCHIVE_KEY_ENV: key}), TestClient(main.app) as client:
            archive = client.get('/api/libraries/operations/1.0.0/archive')
            self.assertEqual(archive.status_code, 200, archive.text)
            with ZipFile(io.BytesIO(archive.content)) as sealed:
                self.assertEqual(set(sealed.namelist()), {'manifest.json', 'library.aes'})
                metadata = json.loads(sealed.read('manifest.json'))
                metadata['name'] = 'Changed metadata'
                with ZipFile(tampered := io.BytesIO(), 'w') as modified:
                    modified.writestr('manifest.json', json.dumps(metadata))
                    modified.writestr('library.aes', sealed.read('library.aes'))
            with self.assertRaisesRegex(ValueError, 'authenticate'):
                libraries.read_archive(tampered.getvalue())
            self.assertTrue(describe(archive.content)['protected'])
            self.assertEqual(libraries.digest(libraries.read_archive(archive.content)), libraries.digest(release))
            self.assertEqual(libraries.digest(libraries.read_archive(legacy)), libraries.digest(release))
            item = self.attach(client, Project(id='managed-app', name='Managed').model_dump(), release, 'ops').json()['project']
            self.assertEqual(client.post('/api/projects', json=item).status_code, 200)
            self.assertEqual(client.get('/api/projects/managed-app/package').status_code, 403)
            rejected = client.post('/api/projects/managed-app/package/deploy',
                                   json={'controlPlaneUrl': 'https://other.example', 'deploymentEnvironment': 'local'})
            self.assertEqual(rejected.status_code, 403)
            original_client = httpx.AsyncClient
            received = []
            def control_plane(request):
                received.append((request.url.host, request.url.path))
                return httpx.Response(200, json={'packageId': 'library-package'} if request.url.path == '/api/packages' else {'id': 'deployment'})
            with patch.dict(os.environ, {'MINA_LIBRARY_CONTROL_PLANE_URL': 'https://approved.example'}), \
                 patch.object(main, 'build_deployment_archive', return_value=(b'test-package', 'app.mpkg', 'application/zip', {})), \
                 patch.object(main.httpx, 'AsyncClient', side_effect=lambda **options: original_client(transport=httpx.MockTransport(control_plane), **options)):
                request = {'controlPlaneUrl': 'https://approved.example', 'deploymentEnvironment': 'local', 'start': False}
                self.assertEqual(client.post('/api/projects/managed-app/package/deploy', json={**request, 'verifyTls': False}).status_code, 403)
                approved = client.post('/api/projects/managed-app/package/deploy', json=request)
                self.assertEqual(approved.status_code, 200, approved.text)
                self.assertEqual(received, [('approved.example', '/api/packages'), ('approved.example', '/api/deployments')])
            with patch.dict(os.environ, {libraries.ARCHIVE_KEY_ENV: base64.urlsafe_b64encode(os.urandom(32)).decode()}):
                with self.assertRaisesRegex(ValueError, 'authenticate'):
                    libraries.read_archive(archive.content)
        with self.assertRaisesRegex(ValueError, 'requires MINA_LIBRARY_ARCHIVE_KEY'):
            libraries.read_archive(archive.content)

    def test_public_interface_projects_fields_from_private_xsd_dependencies(self):
        prefix = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
        source = Project.model_validate({
            'id': 'author', 'name': 'Author',
            'tasks': [{'id': 'work', 'name': 'Work', 'kind': 'subtask', 'activities': [
                {'id': 'start', 'name': 'Start', 'type': 'start', 'config': {'interfaceSchemaId': 'entry'}},
            ]}],
            'schemas': [
                {'id': 'entry', 'name': 'Entry.xsd', 'source_path': 'contract/Entry.xsd',
                 'content': prefix + '<xs:include schemaLocation="../types/Fields.xsd"/><xs:element name="Record" type="Fields"/></xs:schema>'},
                {'id': 'fields', 'name': 'Fields.xsd', 'source_path': 'types/Fields.xsd',
                 'content': prefix + '<xs:complexType name="Fields"><xs:sequence><xs:element name="orderId" type="xs:string"/></xs:sequence></xs:complexType></xs:schema>'},
            ],
        })
        release = libraries.publish(source, 'contracts', 'Contracts', '1.0.0', '', {'tasks': ['work']})
        libraries.save_release(release)
        with TestClient(main.app) as client:
            installed = self.attach(client, Project(id='consumer', name='Consumer').model_dump(), release, 'contracts')
        self.assertEqual(installed.status_code, 200, installed.text)
        view = installed.json()['project']
        self.assertEqual(view['schemas'], [])
        task = next(item for item in view['tasks'] if item.get('library_origin'))
        self.assertEqual(task['activities'], [])
        self.assertEqual(task['library_contract']['input']['properties']['Record']['properties']['orderId']['type'], 'string')

    def test_package_local_schemas_survive_library_export_and_attachment(self):
        source = Project(id='schemas', name='Schemas', schemas=[
            dict(id=folder+name, name=name+'.json', package_path=folder,
                 content=json.dumps({'$ref':'Type.json'} if name=='Order' else {'title':folder}))
            for folder in ('In', 'Out') for name in ('Type', 'Order')])
        for exports in (['InOrder'], ['InOrder', 'OutOrder']):
            release = libraries.publish(source, 'contracts', 'Contracts', '1.0.0', '', {'schemas':exports})
            restored = libraries.read_archive(libraries.archive_bytes(release))
            self.assertEqual({s.source_path for s in restored.schemas},
                             {key[:-5]+'/'+name+'.json' for key in exports for name in ('Order','Type')})
            pin = libraries.LibraryPin(alias='shared', library=restored.model_dump(), sha256=libraries.digest(restored))
            installed = libraries.pinned_project(Project(id='client', name='Client'), [pin])
            self.assertEqual(len({s.source_path for s in installed.schemas}), 2 * len(exports))
            order = next(s for s in installed.schemas if s.source_path.endswith('/In/Order.json'))
            config = installed.tasks[0].activities[0].config
            config['schemaId'] = order.name
            if len(exports) > 1:
                with self.assertRaisesRegex(ValueError, 'Ambiguous library schema name'):
                    libraries.validate_project_references(installed)
                config['schemaId'] = order.id
            libraries.validate_project_references(installed)
            self.assertEqual(config['schemaId'], order.id)
        self.assertTrue(all(not item.source_path for item in source.schemas))

    def test_publisher_includes_data_format_and_transitive_schema_dependencies(self):
        xsd = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>'
        item = Project.model_validate({'id': 'format', 'name': 'Format', 'schemas': [
            {'id': 'format', 'name': 'Record.json', 'content': '{"dataFormat":{"schemaId":"contract"}}'},
            {'id': 'contract', 'name': 'contract.json', 'source_path': 'types/contract.json',
             'content': '{"$ref":"extra.json#/$defs/Record"}'},
            {'id': 'extra', 'name': 'extra.json', 'source_path': 'types/extra.json',
             'content': '{"$defs":{"Record":{"type":"object"}}}'},
            {'id': 'unused', 'name': 'Unused.xsd', 'content': xsd},
        ], 'tasks': [{'id': 'parse', 'name': 'Parse', 'kind': 'subtask', 'activities': [
            {'id': 'data', 'name': 'Data', 'type': 'flat', 'config': {'dataFormatId': 'format'}},
        ]}]})
        release = libraries.publish(item, 'formats', 'Formats', '1.0.0', '', {'tasks': ['parse']})
        self.assertEqual({asset.id for asset in release.schemas}, {'format', 'contract', 'extra'})
        pin = {'alias': 'shared', 'sha256': libraries.digest(release), 'library': release.model_dump()}
        consumer = Project(id='consumer', name='Consumer', libraries=[pin])
        task = next(task for task in consumer.tasks if task.library_origin)
        self.assertEqual(task.activities[0].config['dataFormatId'], libraries.asset_id('shared', 'format'))
        format_asset = next(asset for asset in consumer.schemas if asset.id == libraries.asset_id('shared', 'format'))
        self.assertEqual(json.loads(format_asset.content)['dataFormat']['schemaId'], libraries.asset_id('shared', 'contract'))
        self.assertTrue(all(not asset.library_origin['public'] for asset in consumer.schemas))

    def test_removed_export_blocks_upgrade_and_removal_of_named_references(self):
        release = libraries.sample_libraries()[0]
        revised = release.model_copy(update={'version': '2.0.0', 'exports': {'tasks': ['handle-exception']}})
        libraries.save_release(revised)
        with TestClient(main.app) as client:
            project = self.attach(client, Project(id='consumer', name='Consumer').model_dump(), release, 'ops').json()['project']
            task = next(item for item in project['tasks'] if item['id'] == libraries.asset_id('ops', 'write-log'))
            reference = f'{task["package_path"]}/{task["name"]}'
            project['tasks'][0]['activities'].append({'id': 'call', 'name': 'Call', 'type': 'call_task', 'config': {'taskId': reference}})
            preview = self.attach(client, project, revised, 'ops', preview=True).json()
            self.assertIn(task['id'], preview['blockedBy'])
            self.assertEqual(self.attach(client, project, revised, 'ops', allow_breaking=True).status_code, 400)
            removal = client.post('/api/libraries/remove', json={'project': project, 'alias': 'ops'})
            self.assertEqual(removal.status_code, 400, removal.text)
            call = project['tasks'][0]['activities'][-1]['config']
            call.clear()
            call['dynamicTaskId'] = '${properties.selectedTask}'
            project['properties']['local'].append({'key': 'selectedTask', 'value': reference})
            self.assertIn(task['id'], self.attach(client, project, revised, 'ops', preview=True).json()['blockedBy'])
            self.assertEqual(client.post('/api/libraries/remove', json={'project': project, 'alias': 'ops'}).status_code, 400)

    def test_boundary_schema_changes_are_reported_on_upgrade(self):
        release = libraries.sample_libraries()[0]
        revised = release.model_copy(deep=True)
        end = next(activity for activity in revised.tasks[0].activities if activity.type == 'end')
        end.config['interfaceSchemaText'] = '{"type":"string"}'
        self.assertTrue(any('WriteLog' in change for change in libraries.broken_exports(release, revised)))

    def test_archive_checks_exact_bytes_in_studio_and_control_plane(self):
        from administrator.app.library_catalog import describe
        release = libraries.sample_libraries()[0]
        archive = libraries.archive_bytes(release)
        with ZipFile(io.BytesIO(archive)) as source:
            with ZipFile(buffer := io.BytesIO(), 'w') as changed:
                changed.writestr('library.json', source.read('library.json') + b' ')
                changed.writestr('manifest.json', source.read('manifest.json'))
        for reader in (describe, libraries.read_archive):
            with self.assertRaisesRegex(ValueError, 'checksum'):
                reader(buffer.getvalue())
        self.assertEqual(describe(archive)['sha256'], libraries.digest(libraries.read_archive(archive)))

    def test_publication_rejects_inline_connection_secrets(self):
        for config in ({'serviceAccountJson': {'private_key': 'inline'}},
                       {'headers': {'X-API-Key': 'inline'}},
                       {'customHeaders': [{'name': 'X-Api-Key', 'value': 'inline'}]},
                       {'openApiApiKeySecrets': {'client-key': 'inline'}},
                       {'DynamicHTTPHeaders': {'Headers': [{'headerName': 'Authorization', 'headerValue': 'inline'}]}}):
            with self.subTest(config=list(config)):
                item = Project(id='author', name='Author', resources=[
                    {'id': 'connection', 'name': 'Connection', 'type': 'pubsub', 'config': config}])
                with self.assertRaisesRegex(ValueError, 'through .*properties|through a project property'):
                    libraries.publish(item, 'shared', 'Shared', '1.0.0', '', {'resources': ['connection']})
        item = Project(id='author', name='Author', resources=[{'id': 'connection', 'name': 'Connection', 'type': 'pubsub',
                       'config': {'serviceAccountJson': '${properties.auth}'}}],
                       properties={'local': [{'key': 'auth', 'value': 'local-value', 'data_type': 'string'}]})
        release = libraries.publish(item, 'shared', 'Shared', '1.0.0', '', {'resources': ['connection']})
        self.assertEqual(release.settings[0].data_type, 'password')
        self.assertNotIn('local-value', release.model_dump_json())

    def test_control_plane_publishes_lists_and_downloads_the_exact_release(self):
        from administrator.app import main as admin

        release = libraries.sample_libraries()[0]
        teams = self.root / 'teams.json'
        teams.write_text(json.dumps([{'id': admin.TECHNOLOGY_TEAM_ID, 'status': 'ACTIVE'}]), encoding='utf-8')
        options = {
            'controlPlaneUrl': 'http://control.example', 'credential': 'library-test-key',
            'library_id': release.id, 'version': release.version, 'sha256': libraries.digest(release),
        }
        real_client = httpx.AsyncClient
        transport = httpx.ASGITransport(app=admin.app)
        def admin_client(**kwargs):
            return real_client(transport=transport, **kwargs)
        with patch.object(admin, 'DATA_DIR', self.root / 'admin'), patch.object(admin, 'TEAMS_FILE', teams), \
             patch.object(admin, 'API_KEY', options['credential']), patch.object(admin, 'AUDIT_FILE', self.root / 'audit.json'), \
             patch.object(main.httpx, 'AsyncClient', side_effect=admin_client), TestClient(main.app) as client:
            publish = client.post('/api/libraries/control-plane/publish', json=options)
            self.assertEqual(publish.status_code, 200, publish.text)
            inventory = client.post('/api/libraries/control-plane/list', json=options)
            self.assertEqual(inventory.json()[0]['sha256'], options['sha256'])
            install = client.post('/api/libraries/control-plane/install', json=options)
            self.assertEqual(install.status_code, 200, install.text)
            self.assertEqual(install.json()['sha256'], options['sha256'])
            archive = next((self.root / 'admin').rglob('library.mlib'))
            archive.unlink()
            self.assertEqual(client.post('/api/libraries/control-plane/install', json=options).status_code, 404)
            self.assertEqual(client.post('/api/libraries/control-plane/publish', json=options).status_code, 200)
            self.assertEqual(client.post('/api/libraries/control-plane/install', json=options).status_code, 200)
            with patch.dict(os.environ, {libraries.ARCHIVE_KEY_ENV: base64.urlsafe_b64encode(os.urandom(32)).decode()}):
                replacement = client.post('/api/libraries/control-plane/publish', json=options)
                self.assertTrue(replacement.json()['protected'], replacement.text)
                self.assertEqual(client.post('/api/libraries/control-plane/install', json=options).status_code, 200)
            self.assertEqual(client.post('/api/libraries/control-plane/publish', json=options).status_code, 409)
            forbidden = client.post('/api/libraries/control-plane/list', json={**options, 'credential': 'invalid'})
            self.assertEqual(forbidden.status_code, 401, forbidden.text)
