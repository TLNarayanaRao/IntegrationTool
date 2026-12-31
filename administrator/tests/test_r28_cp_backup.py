"""Round 28: a backup taken while API usage is written holds a complete database."""
import io
import sqlite3
import threading
import unittest
import zipfile
from contextlib import closing

from administrator.app import api_management, cp_backup
from administrator.app import prod_common as pc
from administrator.tests.test_r28_cp_permissions import PermissionCase

NAME = "production/api-usage.sqlite3"
ADD = "INSERT OR REPLACE INTO usage (hour, deployment, api, route, consumer, key, calls) VALUES (?, 'd', 'a', 'r', 'c', 'k', 1)"


class UsageBackupTests(PermissionCase):
    def database(self, buffer):
        with zipfile.ZipFile(buffer) as archive:
            cp_backup.inspect(archive)  # names, checksums and JSON are right
            self.assertEqual([name for name in archive.namelist() if name.endswith(cp_backup.SQLITE_SIDE_FILES)], [])
            database = sqlite3.connect(":memory:")
            database.deserialize(archive.read(NAME))
        return closing(database)

    def test_a_backup_during_a_write_has_only_finished_work(self):
        with closing(api_management._usage_connection()) as writer:
            writer.execute(ADD, ("kept",))
            writer.commit()
            writer.execute(ADD, ("not finished",))
            self.assertTrue(pc.data_path("api-usage.sqlite3-journal").exists())
            buffer = io.BytesIO()
            cp_backup.write_backup(buffer, False, "test")
            writer.rollback()
        with self.database(buffer) as copy:
            self.assertEqual(copy.execute("SELECT hour FROM usage").fetchall(), [("kept",)])

    def test_backups_while_another_thread_writes_are_all_complete(self):
        stop, problems = threading.Event(), []

        def write():
            try:
                with closing(api_management._usage_connection()) as writer:
                    number = 0
                    while not stop.is_set():
                        number += 1
                        writer.executemany(ADD, [(f"{number}-{row}",) for row in range(50)])
                        writer.commit()
            except Exception as error:
                problems.append(repr(error))
        with closing(api_management._usage_connection()):
            pass
        thread = threading.Thread(target=write)
        thread.start()
        try:
            for _ in range(10):
                buffer = io.BytesIO()
                cp_backup.write_backup(buffer, False, "test")
                with self.database(buffer) as copy:
                    self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    self.assertEqual(copy.execute("SELECT count(*) % 50 FROM usage").fetchone(), (0,))
        finally:
            stop.set()
            thread.join(30)
        self.assertEqual(problems, [])

    def test_a_damaged_database_does_not_stop_the_backup(self):
        path = pc.data_path("api-usage.sqlite3")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a database" * 100)
        buffer = io.BytesIO()
        cp_backup.write_backup(buffer, False, "test")
        with zipfile.ZipFile(buffer) as archive:
            self.assertEqual(archive.read(NAME), b"not a database" * 100)


if __name__ == "__main__":
    unittest.main()
