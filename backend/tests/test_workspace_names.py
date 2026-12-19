import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import store
from app.models import Project, SharedResource, find_subtask


class WorkspaceNamesTests(unittest.TestCase):
    def test_incomplete_workspace_blocks_open_run_and_export_until_repaired(self):
        from fastapi.testclient import TestClient
        from app.main import app

        with tempfile.TemporaryDirectory() as directory, patch.multiple(
                store, PROJECTS_DIR=Path(directory), LEGACY_DB=Path(directory)/'missing.db'):
            project = Project(id='orders', name='Orders', tasks=[{'id':'router', 'name':'Router'}],
                              resources=[{'id':'api', 'name':'API', 'type':'http'}])
            store.save_project(project)
            client = TestClient(app, raise_server_exceptions=False)
            root = store.project_dir(project.id)
            url = '/api/projects/orders'
            for filename in ('tasks/router.json', 'resources/api.json'):
                path = root / filename
                original = path.read_bytes()
                path.unlink()
                for response in (client.get(url), client.get(url+'/export'), client.post(url+'/run', json={})):
                    self.assertEqual(response.status_code, 409, response.text)
                    self.assertIn(path.stem, response.json()['detail'])
                self.assertFalse(path.exists())
                path.write_bytes(original)
            self.assertEqual(client.get(url).json()['tasks'][0]['id'], 'router')

    def test_duplicate_child_files_and_invalid_data_do_not_leak_values(self):
        from fastapi.testclient import TestClient
        from app.main import app

        with tempfile.TemporaryDirectory() as directory, patch.object(store, 'PROJECTS_DIR', Path(directory)):
            store.save_project(Project(id='orders', name='Orders'))
            client = TestClient(app, raise_server_exceptions=False)
            extra = store.project_dir('orders')/'tasks'/'external.json'
            for data in ('{"id":"MAIN"}', '{"id":"main"}', '{"id":', '{"id":"another","kind":"private-value"}'):
                extra.write_text(data)
                response = client.get('/api/projects/orders')
                self.assertEqual(response.status_code, 409, response.text)
                self.assertNotIn('private-value', response.text)
            extra.write_text('{"id":"another","name":"Imported"}')
            self.assertEqual([t.id for t in store.get_project('orders').tasks], ['main','another'])

    def test_unreadable_workspace_never_restores_stale_legacy_data_or_blocks_healthy_projects(self):
        from fastapi.testclient import TestClient
        from app.main import app

        with tempfile.TemporaryDirectory() as directory, patch.multiple(
                store, PROJECTS_DIR=Path(directory)/'projects', LEGACY_DB=Path(directory)/'legacy.db'):
            store.save_project(Project(id='healthy', name='Healthy'))
            store.save_project(Project(id='orders', name='Orders', tasks=[{'id':'latest'}]))
            root = store.project_dir('orders')
            (root/'project.json').unlink()
            conn = sqlite3.connect(store.LEGACY_DB)
            try:
                conn.execute('CREATE TABLE projects (id TEXT PRIMARY KEY, body TEXT)')
                conn.execute('INSERT INTO projects VALUES (?,?)', ('orders',json.dumps({'id':'orders','name':'Stale'})))
                conn.commit()
            finally:
                conn.close()
            client = TestClient(app)
            result = client.get('/api/projects')
            self.assertEqual(result.headers['X-MINA-Unavailable-Projects'], '1')
            self.assertEqual([p['id'] for p in result.json()], ['healthy'])
            self.assertEqual(client.get('/api/projects/orders').status_code, 409)
            self.assertEqual([p['id'] for p in client.get('/api/workspace/projects').json()], ['healthy'])
            self.assertTrue((root/'tasks'/'latest.json').is_file())
            self.assertFalse((root/'project.json').exists())

    def test_copied_descriptor_cannot_override_workspace_summary(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
                store, PROJECTS_DIR=Path(directory), LEGACY_DB=Path(directory)/'missing.db'):
            store.save_project(Project(id='orders', name='Orders'))
            store.write_json(Path(directory)/'unrelated'/'project.json', {'id':'orders', 'name':'Other'})
            self.assertEqual([s['name'] for s in store.list_project_summaries()], ['Orders'])

    def test_legacy_migration_isolates_corrupt_and_mismatched_rows(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
                store, PROJECTS_DIR=Path(directory)/'projects', LEGACY_DB=Path(directory)/'legacy.db'):
            conn = sqlite3.connect(store.LEGACY_DB)
            try:
                conn.execute('CREATE TABLE projects (id TEXT PRIMARY KEY, body TEXT)')
                conn.executemany('INSERT INTO projects VALUES (?,?)', [
                    ('bad','{'), ('wrong', json.dumps({'id':'orders','name':'Wrong'})),
                    ('orders',json.dumps({'id':'orders','name':'Orders'}))])
                conn.commit()
            finally:
                conn.close()
            self.assertEqual([s['name'] for s in store.list_project_summaries()], ['Orders'])
            self.assertEqual(store.get_project('orders').name, 'Orders')
            self.assertIsNone(store.get_project('wrong'))

    def test_save_rejects_new_collisions_and_keeps_legacy_projects_editable(self):
        project = Project(id='names', name='Names', tasks=[
            {'id':'first', 'name':'Read Orders', 'package_path':'Default'},
            {'id':'second', 'name':'read-orders', 'package_path':'Orders'},
        ])
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
                store, PROJECTS_DIR=Path(directory) / 'projects', LEGACY_DB=Path(directory) / 'legacy.db'):
            store.save_project(project, enforce_names=True)
            project.tasks[1].package_path = 'default'
            with self.assertRaisesRegex(ValueError, 'already exists in package'):
                store.save_project(project, enforce_names=True)
            store.save_project(project)  # Legacy import keeps both items available for repair.
            store.save_project(project, enforce_names=True)
            project.tasks[1].name = 'Receive Orders'
            store.save_project(project, enforce_names=True)
            project.resources.append(SharedResource(id='resource',type='http',name='READ-ORDERS',package_path='Default'))
            with self.assertRaisesRegex(ValueError, 'already exists in package'):
                store.save_project(project, enforce_names=True)

    def test_failed_save_restores_modified_deleted_and_new_assets(self):
        project = Project(id='orders', name='Original',
            tasks=[dict(id=key, name=key) for key in ('router', 'main')],
            resources=[dict(id=key, type='http', name=key) for key in ('web', 'api')])
        with tempfile.TemporaryDirectory() as directory, patch.object(store, 'PROJECTS_DIR', Path(directory)):
            store.save_project(project)
            before = store.get_project(project.id)
            self.assertEqual([t.id for t in before.tasks], ['router', 'main'])
            self.assertEqual([r.id for r in before.resources], ['web', 'api'])
            project.name = 'Changed'
            project.tasks[0].name = 'Updated'
            project.tasks.pop()
            project.resources.pop()
            project.resources.append(SharedResource(id='new', type='http', name='New'))
            replace = Path.replace

            def locked(path, target):
                if target.name == 'project.json':
                    raise PermissionError('descriptor locked')
                return replace(path, target)

            with patch.object(Path, 'replace', locked), self.assertRaisesRegex(PermissionError, 'descriptor locked'):
                store.save_project(project)
            self.assertEqual(store.get_project(project.id).model_dump(), before.model_dump())
            self.assertFalse(list(Path(directory).rglob('*.tmp')))
            store.save_project(project)
            reopened = store.get_project(project.id)
            self.assertEqual([t.name for t in reopened.tasks], ['Updated'])
            self.assertEqual([r.id for r in reopened.resources], ['web', 'new'])

    def test_project_case_alias_cannot_replace_read_or_delete_another_workspace(self):
        with tempfile.TemporaryDirectory() as directory, patch.multiple(
                store, PROJECTS_DIR=Path(directory), LEGACY_DB=Path(directory)/'missing.db'):
            store.save_project(Project(id='Orders', name='Original'))
            with self.assertRaisesRegex(ValueError, 'conflicts|does not match'):
                store.save_project(Project(id='orders', name='Unrelated'))
            self.assertIsNone(store.get_project('orders'))
            self.assertFalse(store.delete_project('orders'))
            self.assertEqual(store.get_project('Orders').name, 'Original')
            store.save_project(Project(id='Orders', name='Updated'))
            self.assertEqual(store.get_project('Orders').name, 'Updated')

    def test_duplicate_schema_id_cannot_replace_saved_project(self):
        from app.models import SchemaAsset

        with tempfile.TemporaryDirectory() as directory, patch.object(store, 'PROJECTS_DIR', Path(directory)):
            project = Project(id='test', name='Original', schemas=[
                SchemaAsset(id='contract', name='Orders', content='{}')])
            store.save_project(project)
            project.name = 'Invalid'
            project.schemas.append(SchemaAsset(
                id='contract', name='Invoices', package_path='Billing', content='{}'))
            for identity in ('contract', 'Contract'):
                project.schemas[-1].id = identity
                with self.assertRaisesRegex(ValueError, 'Schema identifiers'):
                    store.save_project(project, enforce_names=True)
            saved = store.get_project('test')
            self.assertEqual(saved.name, 'Original')
            self.assertEqual([schema.name for schema in saved.schemas], ['Orders'])

    def test_deep_groups_validate_ownership_and_detect_disconnected_cycles(self):
        count = 2000
        task = dict(id='main', name='Main',
            activities=[dict(id=f'a{i}', name='Action', type='basic') for i in range(count)],
            groups=[dict(id=f'g{i}', name='Scope', type='scope', member_activity_ids=[f'a{i}'],
                         parent_group_id=f'g{i-1}' if i else None) for i in range(count)])
        self.assertEqual(len(Project(id='p', name='P', tasks=[task]).tasks[0].groups), count)
        task['groups'][1000]['parent_group_id'] = 'g1999'
        with self.assertRaisesRegex(ValueError, 'parent cycle'):
            Project(id='p', name='P', tasks=[task])
        task['groups'][1000]['parent_group_id'] = 'g999'
        task['groups'][-1]['member_activity_ids'].append('a0')
        with self.assertRaisesRegex(ValueError, 'more than one group'):
            Project(id='p', name='P', tasks=[task])

    def test_subtasks_can_be_selected_by_id_or_qualified_name(self):
        project = Project(id='names', name='Names', tasks=[
            {'id':'first','kind':'subtask','name':'Validate','package_path':'Default'},
            {'id':'second','kind':'subtask','name':'Validate','package_path':'Orders/Inbound'},
        ])
        self.assertIsNone(find_subtask(project.tasks, 'Validate'))
        self.assertEqual(find_subtask(project.tasks, 'orders/inbound/validate').id, 'second')
        self.assertEqual(find_subtask(project.tasks, 'first').id, 'first')
