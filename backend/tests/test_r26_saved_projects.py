"""Saved projects: when each was changed, how many tasks it has, and copying one."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import store


def project(project_id='orders', name='Orders', **more):
    return {'id': project_id, 'name': name, 'tasks': [
        {'id': task, 'name': task, 'activities': [
            {'id': 'Start', 'type': 'start', 'name': 'Start', 'position': {'x': 1, 'y': 1}, 'config': {}},
            {'id': 'Log', 'type': 'log', 'name': 'Log', 'position': {'x': 2, 'y': 1}, 'config': {'inputMappings': {'message': '"höhe 🌹"'}}}],
         'transitions': [{'id': 'e1', 'source': 'Start', 'target': 'Log', 'type': 'success'}]}
        for task in ('main', 'second')], **more}


class SavedProjectTests(unittest.TestCase):
    def setUp(self):
        from app.main import app
        self.client = TestClient(app, raise_server_exceptions=False, headers={'origin': 'http://testserver'})
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'projects'
        workspace = patch.multiple(store, PROJECTS_DIR=self.root, LEGACY_DB=Path(folder.name) / 'missing.db')
        workspace.start()
        self.addCleanup(workspace.stop)

    def save(self, **more):
        response = self.client.post('/api/projects', json=project(**more))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def listed(self):
        return {item['id']: item for item in self.client.get('/api/workspace/projects').json()}

    def copy(self, name, project_id='orders'):
        return self.client.post(f'/api/projects/{project_id}/copy', json={'name': name})

    def test_the_list_tells_when_a_project_changed_and_how_many_tasks_it_has(self):
        self.save()
        os.utime(self.root / 'orders' / 'project.json', (1_000_000_000, 1_000_000_000))
        for path in (self.root / 'orders' / 'tasks').glob('*.json'):
            os.utime(path, (1_000_000_000, 1_000_000_000))
        self.assertEqual(self.listed()['orders'], {'id': 'orders', 'name': 'Orders', 'environment': 'local', 'tasks': 2,
                                                   'changedAt': '2001-09-09T01:46:40+00:00'})

    def test_a_change_of_one_task_counts_as_a_change_of_the_project(self):
        self.save()
        for path in (self.root / 'orders').rglob('*.json'):
            os.utime(path, (1_000_000_000, 1_000_000_000))
        os.utime(self.root / 'orders' / 'tasks' / 'second.json', (1_100_000_000, 1_100_000_000))
        self.assertTrue(self.listed()['orders']['changedAt'].startswith('2004-11-09'))

    def test_a_copy_has_its_own_id_and_the_same_design(self):
        original = self.save(description='Nightly orders', packaging={'artifact_name': 'orders-app', 'version': '2.1.0'})
        response = self.copy('  Orders for Köln 🌹 ')
        self.assertEqual(response.status_code, 200, response.text)
        copied = self.client.get(f"/api/projects/{response.json()['id']}").json()
        self.assertEqual(copied['name'], 'Orders for Köln 🌹')
        self.assertRegex(copied['id'], r'^orders-for-k-ln-[0-9a-f-]{36}$')
        for key in ('tasks', 'resources', 'properties', 'description', 'active_task_id'):
            self.assertEqual(copied[key], original[key], key)
        self.assertEqual(copied['packaging']['artifact_name'], '', 'the copy must not build a package named like the original')
        self.assertEqual(copied['packaging']['version'], '2.1.0')
        self.assertEqual(self.client.get('/api/projects/orders').json(), original, 'the original is untouched')

    def test_a_copy_keeps_the_passwords_of_the_original(self):
        self.save(properties={'local': [{'key': 'db.password', 'value': 'secret-1', 'data_type': 'password'}]})
        copied = self.copy('Copy').json()['id']
        read = lambda item: next(entry.value for entry in store.get_project(item).properties['local'] if entry.key == 'db.password')
        self.assertEqual(read(copied), 'secret-1')
        self.assertEqual(read(copied), read('orders'))
        stored = (self.root / copied / 'project.json').read_text(encoding='utf-8')
        self.assertNotIn('secret-1', stored, 'the password is stored encrypted')

    def test_two_copies_with_one_name_are_two_projects(self):
        self.save()
        first, second = self.copy('Same').json()['id'], self.copy('Same').json()['id']
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.listed()), 3)

    def test_a_name_that_cannot_be_used_is_refused_and_nothing_is_stored(self):
        self.save()
        for name in ('', '   ', 'x' * 121, 'a\nb', 'a\x00b'):
            self.assertEqual(self.copy(name).status_code, 400, repr(name))
        self.assertEqual(list(self.listed()), ['orders'])

    def test_a_name_without_latin_letters_still_makes_a_valid_id(self):
        self.save()
        for name in ('注文', '🌹🌹', '...', 'CON'):
            response = self.copy(name)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(self.client.get(f"/api/projects/{response.json()['id']}").status_code, 200)

    def test_copying_a_project_that_does_not_exist_says_so(self):
        self.assertEqual(self.copy('Copy', 'missing').status_code, 404)


if __name__ == '__main__':
    unittest.main()
