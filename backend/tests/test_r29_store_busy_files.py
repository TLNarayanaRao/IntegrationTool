"""Saving, listing and deleting while other users read the same workspace files."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import store
from app.models import Project


class BusyFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        for patched in (patch.object(store, 'DATA_DIR', self.data), patch.object(store, 'PROJECTS_DIR', self.data / 'projects'),
                        patch.object(store, 'LEGACY_DB', self.data / 'mina.db')):
            patched.start()
            self.addCleanup(patched.stop)

    def save(self, description=''):
        store.save_project(Project.model_validate({'id': 'orders', 'name': 'Orders', 'description': description}))

    def test_a_save_waits_for_a_reader_of_the_same_file(self):
        self.save()
        reading = threading.Event()

        def read():
            with open(self.data / 'projects' / 'orders' / 'project.json', encoding='utf-8') as file:
                reading.set()
                time.sleep(0.08)
                file.read()
        reader = threading.Thread(target=read)
        reader.start()
        reading.wait(5)
        self.save('new')
        reader.join()
        self.assertEqual(store.get_project('orders').description, 'new')

    def test_saves_go_on_while_projects_are_listed(self):
        self.save()
        stop, failures = threading.Event(), []

        def list_again_and_again():
            while not stop.is_set():
                if [item['id'] for item in store.list_project_summaries()] != ['orders']:
                    failures.append('missing')
        readers = [threading.Thread(target=list_again_and_again) for _ in range(3)]
        for reader in readers:
            reader.start()
        try:
            for number in range(60):
                self.save(str(number))
        finally:
            stop.set()
            for reader in readers:
                reader.join()
        self.assertEqual((failures, store.get_project('orders').description), ([], '59'))
        self.assertTrue(store.delete_project('orders'))

    def test_listing_does_not_wait_for_the_store(self):
        self.save()
        result = []
        with store.STORE_LOCK:
            worker = threading.Thread(target=lambda: result.extend(store.list_project_summaries()))
            worker.start()
            worker.join(5)
        self.assertEqual(len(result), 1)

    def test_a_file_that_stays_in_use_is_reported(self):
        with patch.object(store.time, 'sleep'), self.assertRaises(PermissionError):
            store._while_in_use(lambda: (_ for _ in ()).throw(PermissionError(13, 'in use')))


if __name__ == '__main__':
    unittest.main()
