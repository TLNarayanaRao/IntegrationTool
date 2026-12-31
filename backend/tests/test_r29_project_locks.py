"""One user at a time per saved project: the lock file and every route that opens or changes a project."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient

from app import main, project_locks as locks, store

ANNA = {'X-MINA-Studio-Session': 'anna-window-1.anna-browser', 'X-MINA-Studio-User': 'Anna'}
ANNA_2 = {'X-MINA-Studio-Session': 'anna-window-2.anna-browser', 'X-MINA-Studio-User': 'Anna'}
BEN = {'X-MINA-Studio-Session': 'ben-window-1.ben-browser', 'X-MINA-Studio-User': quote('Bén 🙂')}


def design(identity='orders', name='Orders'):
    return {'id': identity, 'name': name, 'tasks': [{'id': 'main', 'name': 'Main', 'activities': [], 'transitions': []}]}


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        for patched in (patch.object(store, 'DATA_DIR', self.data), patch.object(store, 'PROJECTS_DIR', self.data / 'projects'),
                        patch.object(store, 'LEGACY_DB', self.data / 'mina.db'), patch.object(main, '_record_project_version')):
            patched.start()
            self.addCleanup(patched.stop)

    @property
    def lock_file(self):
        return self.data / 'locks' / 'projects' / 'orders.lock'


class LockFile(Workspace):
    def setUp(self):
        super().setUp()
        self.anna = locks.window('anna-window-1.anna-browser', name='Anna', address='10.0.0.5')
        self.anna_2 = locks.window('anna-window-2.anna-browser', name='Anna', address='10.0.0.5')
        self.ben = locks.window('ben-window-1.ben-browser', name='Ben', address='10.0.0.6')

    def test_one_window_holds_a_project_until_it_gives_it_back(self):
        locks.acquire('orders', self.anna)
        locks.acquire('orders', self.anna)  # opening again in the same window is no conflict
        with self.assertRaises(locks.ProjectLocked) as refused:
            locks.acquire('orders', self.ben)
        self.assertIn('Anna on 10.0.0.5', str(refused.exception))
        self.assertFalse(refused.exception.own)
        self.assertFalse(locks.release('orders', self.ben))
        self.assertTrue(locks.release('orders', self.anna))
        self.assertFalse(self.lock_file.exists())
        locks.acquire('orders', self.ben)

    def test_letter_case_does_not_open_a_second_lock(self):
        locks.acquire('Orders', self.anna)
        with self.assertRaises(locks.ProjectLocked):
            locks.acquire('ORDERS', self.ben)

    def test_another_user_can_never_take_over(self):
        locks.acquire('orders', self.anna)
        with self.assertRaises(locks.ProjectLocked):
            locks.acquire('orders', self.ben, take_over=True)

    def test_the_same_browser_is_refused_first_and_may_then_move_the_project(self):
        locks.acquire('orders', self.anna)
        with self.assertRaises(locks.ProjectLocked) as refused:
            locks.acquire('orders', self.anna_2)
        self.assertTrue(refused.exception.own)
        locks.acquire('orders', self.anna_2, take_over=True)
        self.assertEqual([item['projectId'] for item in locks.refresh(['orders'], self.anna)], ['orders'])

    def test_a_crashed_window_blocks_for_five_minutes_only(self):
        with patch.object(locks, '_now', return_value=1_000_000.0):
            locks.acquire('orders', self.anna)
        with patch.object(locks, '_now', return_value=1_000_000.0 + locks.STALE_SECONDS - 5):
            with self.assertRaises(locks.ProjectLocked):
                locks.acquire('orders', self.ben)
        with patch.object(locks, '_now', return_value=1_000_000.0 + locks.STALE_SECONDS + 5):
            locks.acquire('orders', self.ben)
            # Anna's computer wakes up: it is told, and does not take the project back.
            self.assertEqual(locks.refresh(['orders'], self.anna)[0]['openedBy'], 'Ben on 10.0.0.6')
            self.assertFalse(locks.release('orders', self.anna))

    def test_refreshing_keeps_the_lock_and_its_start(self):
        with patch.object(locks, '_now', return_value=1_000_000.0):
            opened = locks.acquire('orders', self.anna)['openedAt']
        for minute in range(1, 10):
            with patch.object(locks, '_now', return_value=1_000_000.0 + 60 * minute):
                self.assertEqual(locks.refresh(['orders'], self.anna), [])
        with patch.object(locks, '_now', return_value=1_000_000.0 + 600):
            with self.assertRaises(locks.ProjectLocked) as refused:
                locks.acquire('orders', self.ben)
        self.assertEqual(refused.exception.detail['openedAt'], opened)

    def test_a_damaged_lock_file_blocks_until_it_is_old(self):
        self.lock_file.parent.mkdir(parents=True)
        self.lock_file.write_text('{"sess', encoding='utf-8')
        with self.assertRaises(locks.ProjectLocked):
            locks.acquire('orders', self.ben)
        old = locks._now() - locks.STALE_SECONDS - 10
        os.utime(self.lock_file, (old, old))
        locks.acquire('orders', self.ben)

    def test_the_lock_file_does_not_reveal_the_window_identity(self):
        locks.acquire('orders', self.anna)
        text = self.lock_file.read_text(encoding='utf-8')
        self.assertNotIn('anna-window-1', text)
        self.assertNotIn('anna-browser', text)

    def test_the_desktop_app_reopens_its_own_project_after_a_crash(self):
        with patch.object(locks.getpass, 'getuser', return_value='anna'):
            before = locks.window('desktop-run-1.desktop-anna', desktop=True, address='127.0.0.1')
            after = locks.window('desktop-run-2.desktop-anna', desktop=True, address='127.0.0.1')
        with patch.object(locks.getpass, 'getuser', return_value='ben'):
            ben = locks.window('desktop-run-3.desktop-ben', desktop=True, address='127.0.0.1')
        locks.acquire('orders', before)
        with self.assertRaises(locks.ProjectLocked) as refused:
            locks.acquire('orders', ben)
        self.assertIn('anna on ', str(refused.exception))
        locks.acquire('orders', after)

    def test_many_windows_at_once_give_one_owner(self):
        from concurrent.futures import ThreadPoolExecutor

        def attempt(number):
            try:
                locks.acquire('orders', locks.window(f'window-{number:04}.browser-{number:04}'))
                return True
            except locks.ProjectLocked:
                return False
        with ThreadPoolExecutor(16) as pool:
            self.assertEqual(sum(pool.map(attempt, range(48))), 1)

    def test_only_a_well_formed_identity_names_a_window(self):
        for value in (None, '', 'short', 'x' * 65, 'anna window 1', 'anna-window-1.b'):
            self.assertIsNone(locks.window(value), value)
        self.assertEqual(locks.window('anna-window-1', name='A\r\nB\x00').user, 'AB')


class Routes(Workspace):
    def setUp(self):
        super().setUp()
        self.client = TestClient(main.app, base_url='http://localhost')
        self.assertEqual(self.client.post('/api/projects', json=design()).status_code, 200)

    def lock(self, action, who, ids=('orders',), **more):
        return self.client.post(f'/api/project-locks/{action}', json={'projectIds': list(ids), **more}, headers=who)

    def upload(self, who, **form):
        return self.client.post('/api/projects/import', headers=who, data=form,
                                files={'file': ('orders.json', json.dumps(design(name='Imported')), 'application/json')})

    def test_a_second_user_is_refused_with_the_name_of_the_first(self):
        self.assertEqual(self.lock('open', ANNA).status_code, 200)
        refused = self.lock('open', BEN)
        self.assertEqual(refused.status_code, 423)
        detail = refused.json()['detail']
        self.assertEqual((detail['code'], detail['projectId'], detail['ownWindow']), ('project_locked', 'orders', False))
        self.assertIn('Anna', detail['message'])
        self.lock('release', ANNA)
        self.assertEqual(self.lock('open', BEN).status_code, 200)
        self.assertIn('Bén 🙂', self.lock('open', ANNA).json()['detail']['openedBy'])

    def test_nobody_else_can_change_an_open_project(self):
        self.lock('open', ANNA)
        for who in (BEN, ANNA_2, {}):
            with self.subTest(who=who):
                self.assertEqual(self.client.put('/api/projects/orders', json=design(name='Other'), headers=who).status_code, 423)
                self.assertEqual(self.client.post('/api/projects', json=design(name='Other'), headers=who).status_code, 423)
                self.assertEqual(self.client.delete('/api/projects/orders', headers=who).status_code, 423)
                self.assertEqual(self.client.post('/api/projects/orders/versions', json={'label': 'x'}, headers=who).status_code, 423)
                self.assertEqual(self.upload(who).status_code, 423)
                self.assertEqual(self.upload(who, overwrite='true').status_code, 423)
        self.assertEqual(self.client.get('/api/projects/orders').json()['name'], 'Orders')
        self.assertEqual(self.client.put('/api/projects/orders', json=design(name='Mine'), headers=ANNA).status_code, 200)

    def test_the_api_blueprint_update_is_refused_too(self):
        self.lock('open', ANNA)
        body = {'resourceId': 'r', 'document': '{}', 'operationIds': [], 'expectedRevision': 'x', 'reviewed': True, 'previewToken': 'x'}
        answer = self.client.post('/api/projects/orders/api-blueprint/apply', json=body, headers=BEN)
        self.assertEqual(answer.status_code, 423, answer.text)

    def test_an_import_reserves_the_project(self):
        self.assertEqual(self.upload(ANNA, overwrite='true').status_code, 200)
        self.assertEqual(self.lock('open', BEN).status_code, 423)

    def test_without_an_open_window_scripts_work_as_before(self):
        self.assertEqual(self.client.put('/api/projects/orders', json=design(name='Script')).status_code, 200)
        self.assertEqual(self.upload({}, overwrite='true').status_code, 200)
        self.assertFalse(self.lock_file.exists())
        self.assertEqual(self.client.delete('/api/projects/orders').status_code, 200)

    def test_deleting_a_project_removes_its_lock(self):
        self.lock('open', ANNA)
        self.assertEqual(self.client.delete('/api/projects/orders', headers=ANNA).status_code, 200)
        self.assertFalse(self.lock_file.exists())

    def test_a_copy_of_a_locked_project_can_be_made_and_opened(self):
        self.lock('open', ANNA)
        copied = self.client.post('/api/projects/orders/copy', json={'name': 'Orders-Copy'}, headers=BEN)
        self.assertEqual(copied.status_code, 200)
        self.assertEqual(self.lock('open', BEN, [copied.json()['id']]).status_code, 200)

    def test_the_list_of_saved_projects_says_who_has_one_open(self):
        self.lock('open', ANNA)
        self.assertIn('Anna', self.client.get('/api/workspace/projects', headers=BEN).json()[0]['openedBy'])
        self.assertEqual(self.client.get('/api/workspace/projects', headers=ANNA_2).json()[0]['openedBy'], 'another window of this browser')
        self.assertNotIn('openedBy', self.client.get('/api/workspace/projects', headers=ANNA).json()[0])

    def test_refresh_reports_a_project_another_window_took(self):
        self.lock('open', ANNA)
        self.assertEqual(self.lock('refresh', ANNA).json(), {'lost': []})
        self.assertEqual(self.lock('open', ANNA_2, takeOver=True).status_code, 200)
        lost = self.lock('refresh', ANNA).json()['lost']
        self.assertEqual((lost[0]['projectId'], lost[0]['ownWindow']), ('orders', True))
        self.assertEqual(self.client.put('/api/projects/orders', json=design(name='Late'), headers=ANNA).status_code, 423)

    def test_a_workspace_that_cannot_be_written_is_explained(self):
        with patch.object(locks, 'acquire', side_effect=PermissionError(13, 'Permission denied')):
            answer = self.lock('open', ANNA)
        self.assertEqual(answer.status_code, 500)
        self.assertIn('writable', answer.json()['detail'])

    def test_bad_requests(self):
        self.assertEqual(self.lock('open', {}).status_code, 400)
        self.assertIn(self.lock('open', ANNA, ['../x']).status_code, (400, 404))


if __name__ == '__main__':
    unittest.main()
