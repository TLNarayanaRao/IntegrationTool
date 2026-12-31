"""Database and file settings that had no effect, and the features added with them."""
import errno
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from app import jdbc, jdbc_pool
from app.file_batches import read_file_batch
from app.file_operations import FileWaitTimeoutError, file_activity, file_poll_events, file_poll_finish
from app.jdbc import JdbcAdapterError, execute


def fault(case, expected, connection, config, *args):
    with case.assertRaises(JdbcAdapterError) as raised:
        execute(connection, config, *args)
    case.assertEqual(raised.exception.fault_type, expected, raised.exception)
    return str(raised.exception)


class SqliteSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = {'driver': 'sqlite', 'url': str(Path(folder.name, 'a.db'))}
        execute(self.db, {'operation': 'direct', 'sql': 'CREATE TABLE t(id INTEGER PRIMARY KEY, body TEXT, at TEXT)'})

    def test_objects_are_written_as_json_text(self):
        value = {'name': 'caf\u00e9', 'items': [1, 2]}
        for kind in ('json', 'string', None):
            declared = [{'name': 'body', 'type': kind}] if kind else []
            execute(self.db, {'operation': 'insert', 'sql': 'INSERT INTO t(body) VALUES (:body)', 'preparedParameters': declared, 'parameters': {'body': value}})
        rows = execute(self.db, {'sql': 'SELECT body FROM t'})['rows']
        self.assertEqual({row['body'] for row in rows}, {'{"name":"caf\u00e9","items":[1,2]}'})

    def test_result_settings(self):
        execute(self.db, {'operation': 'insert', 'sql': 'INSERT INTO t(body) VALUES (:b)', 'parameters': {'b': 'a\x01b\tc'}})
        query = {'sql': 'SELECT body, at FROM t'}
        self.assertEqual(execute(self.db, query)['rows'], [{'body': 'a\x01b\tc', 'at': None}])
        self.assertEqual(execute(self.db, {**query, 'interpretInvalidXmlChars': True, 'omitNullColumns': True})['rows'], [{'body': 'a_x0001_b\tc'}])

    def test_server_time_zone(self):
        sent = {'operation': 'insert', 'sql': 'INSERT INTO t(at) VALUES (:at)', 'preparedParameters': [{'name': 'at', 'type': 'timestamp'}]}
        for zone in ('Asia/Kolkata', '+05:30'):
            execute(self.db, {**sent, 'parameters': {'at': '2026-01-02T00:00:00Z'}, 'ServerTimeZone': zone})
        execute(self.db, {**sent, 'batchUpdate': True, 'records': [['2026-01-02T00:00:00Z']], 'sql': 'INSERT INTO t(at) VALUES (?)', 'ServerTimeZone': 'UTC'})
        self.assertEqual([row['at'] for row in execute(self.db, {'sql': 'SELECT at FROM t'})['rows']],
                         ['2026-01-02T05:30:00', '2026-01-02T05:30:00', '2026-01-02T00:00:00'])
        fault(self, 'InvalidTimeZoneException', self.db, {'sql': 'SELECT 1 AS a', 'ServerTimeZone': 'Mars/Base'})

    def test_returning_keeps_the_write_outputs(self):
        output = execute(self.db, {'operation': 'insert', 'sql': "INSERT INTO t(body) VALUES ('x') RETURNING id"})
        self.assertEqual((output['noOfUpdates'], output['lastInsertId'], output['rows']), (1, 1, [{'id': 1}]))

    def test_binary_columns_in_the_designer_and_in_json(self):
        from fastapi.testclient import TestClient
        from app.json_exact import dumps_exact
        from app.main import app
        from app.models import Project
        execute(self.db, {'operation': 'direct', 'sql': "CREATE TABLE files AS SELECT x'ff0080' AS body"})
        folder = Path(self.db['url']).parent
        query = {'operation': 'query', 'resourceId': 'db', 'sql': 'SELECT body FROM files'}
        self.assertEqual(execute(self.db, query)['rows'], [{'body': b'\xff\x00\x80'}])
        self.assertEqual(dumps_exact([b'\xff\x00\x80']), '["/wCA"]')
        database = {'id': 'db', 'name': 'DB', 'type': 'jdbc', 'config': self.db}
        project = Project.model_validate({'id': 'blob', 'name': 'Blob', 'resources': [database], 'tasks': [{'id': 't', 'name': 'T', 'kind': 'subtask', 'activities': [
            {'id': 'q', 'type': 'jdbc', 'name': 'Q', 'config': query},
            {'id': 'w', 'type': 'file', 'name': 'W', 'config': {'operation': 'write', 'writeAs': 'Binary', 'path': str(folder / 'o.bin'), 'inputMappings': {'binaryContent': '${activities.q.output.rows.0.body}'}}},
            {'id': 'j', 'type': 'json', 'name': 'J', 'config': {'operation': 'render', 'inputMappings': {'data': '${activities.q.output.rows}'}}}],
            'transitions': [{'id': 'a', 'source': 'q', 'target': 'w'}, {'id': 'b', 'source': 'w', 'target': 'j'}]}]})
        with patch('app.main.get_project', return_value=project), TestClient(app) as client:
            answer = client.post('/api/jdbc/test-query', json={'resource': database, 'operation': 'query', 'config': query})
            self.assertEqual((answer.status_code, answer.json()['rows']), (200, [{'body': '/wCA'}]), answer.text)
            state = client.post('/api/projects/blob/debug', json={'task_id': 't', 'environment': 'local', 'breakpoints': []}).json()
            deadline = time.monotonic() + 10
            while state.get('status') in ('running', 'paused') and time.monotonic() < deadline:
                if state['status'] == 'paused': client.post(f"/api/debug/{state['sessionId']}/action", json={'action': 'continue'})
                time.sleep(.05)
                answer = client.get(f"/api/debug/{state['sessionId']}")
                self.assertEqual(answer.status_code, 200, answer.text)
                state = answer.json()
        self.assertEqual(state['status'], 'completed', state)
        self.assertEqual((folder / 'o.bin').read_bytes(), b'\xff\x00\x80')
        self.assertIn('/wCA', json.dumps(state))

    def test_connection_override(self):
        other = str(Path(self.db['url']).with_name('b.db'))
        execute({'driver': 'sqlite', 'url': other}, {'operation': 'direct', 'sql': "CREATE TABLE only_b AS SELECT 5 AS n"})
        query = {'sql': 'SELECT n FROM only_b', 'overrideUrl': other}
        fault(self, 'JDBCSQLException', self.db, query)  # not selected: the mapping has no effect
        self.assertEqual(execute(self.db, {**query, 'overrideJdbcConnection': True})['rows'], [{'n': 5}])
        session = jdbc.connect(self.db)
        try: fault(self, 'JDBCTransactionException', self.db, {**query, 'overrideJdbcConnection': True}, session, False)
        finally: session.close()
        message = fault(self, 'InvalidInputException', {'driver': 'oracle', 'url': 'jdbc:oracle:thin:@//a/b'},
                        {'sql': 'SELECT 1', 'overrideJdbcConnection': True, 'overrideHost': 'c'})
        self.assertIn('override the JDBC URL', message)

    def test_mapped_statement_follows_its_option(self):
        both = {'sql': "SELECT 'written' AS a", 'SqlStatement': "SELECT 'mapped' AS a"}
        for option, expected in (({}, 'mapped'), ({'overrideSqlStatement': True}, 'mapped'), ({'overrideSqlStatement': False}, 'written'), ({'overrideSqlStatement': 'false'}, 'written')):
            self.assertEqual(execute(self.db, {**both, **option})['rows'], [{'a': expected}], option)
        self.assertEqual(execute(self.db, {'SqlStatement': 'SELECT 1 AS a', 'overrideSqlStatement': False})['rows'], [{'a': 1}])

    def test_wrong_parameter_values_name_the_type(self):
        for kind, value in (('integer', 'x'), ('number', 'x'), ('binary', '%'), ('json', '{')):
            expected = 'InvalidInputException' if kind == 'integer' else 'InvalidSQLTypeException'
            fault(self, expected, self.db, {'operation': 'insert', 'sql': 'INSERT INTO t(body) VALUES (:b)',
                                            'preparedParameters': [{'name': 'b', 'type': kind}], 'parameters': {'b': value}})

    def test_designer_test_of_a_write_changes_nothing(self):
        from fastapi.testclient import TestClient
        from app.main import app
        with TestClient(app) as client:
            answer = client.post('/api/jdbc/test-query', json={'resource': {'id': 'db', 'name': 'db', 'type': 'jdbc', 'config': self.db},
                                 'operation': 'insert', 'config': {'sql': "INSERT INTO t(body) VALUES ('x')"}})
        self.assertEqual((answer.status_code, answer.json()['noOfUpdates'], answer.json()['rolledBack']), (200, 1, True), answer.text)
        self.assertEqual(execute(self.db, {'sql': 'SELECT * FROM t'})['rows'], [])


class StatementTextTests(unittest.TestCase):
    def test_literal_percent_signs(self):
        normal = jdbc._normalize_sql
        self.assertEqual(normal("SELECT '%x%'", {}, 'mysql'), ("SELECT '%x%'", None))
        self.assertEqual(normal("SELECT DATE_FORMAT(a,'%Y') WHERE b=:b AND c LIKE '%s%'", {'b': 1}, 'mysql'), ("SELECT DATE_FORMAT(a,'%%Y') WHERE b=%s AND c LIKE '%%s%%'", [1]))
        self.assertEqual(normal("SELECT '100%' WHERE b=?", [1], 'mysql'), ("SELECT '100%%' WHERE b=%s", [1]))
        # Statements already written for the driver keep their meaning.
        self.assertEqual(normal("SELECT '100%%' WHERE b=%s", [1], 'mysql'), ("SELECT '100%%' WHERE b=%s", [1]))
        self.assertEqual(normal("SELECT '100%%'", None, 'mysql'), ("SELECT '100%'", None))
        self.assertEqual(normal("SELECT '%s%' WHERE b=?", [1], 'postgresql'), ("SELECT '%%s%%' WHERE b=%s", [1]))

    def test_procedure_schema_and_package(self):
        name = lambda driver, **config: jdbc._qualified_procedure({'procedure': 'p', **config}, driver)
        self.assertEqual(name('oracle', schema='hr', catalog='pack'), 'hr.pack.p')
        self.assertEqual(name('sqlserver', catalog='sales'), 'sales.dbo.p')
        self.assertEqual(name('sqlserver', schema='app'), 'app.p')
        self.assertEqual(name('mysql', schema='shop'), 'shop.p')
        self.assertEqual(name('mysql', schema='shop', procedure='other.p'), 'other.p')

    def test_windows_sign_in_reaches_the_java_driver(self):
        url = jdbc._java_jdbc_url({'driver': 'sqlserver', 'host': 'db', 'database': 'a;b', 'authentication': 'Windows Integrated'})
        self.assertIn(';databaseName={a;b};integratedSecurity=true;', url)
        self.assertNotIn('integratedSecurity', jdbc._java_jdbc_url({'driver': 'sqlserver', 'host': 'db'}))

    def test_postgresql_functions_are_selected_and_procedures_called(self):
        class Cursor:
            def __init__(self, kinds): self.kinds, self.statements, self.description = kinds, [], None
            def execute(self, statement, values=()):
                self.statements.append((statement if isinstance(statement, str) else statement.as_string(None), list(values)))
                self.description = [('total',)]
            def fetchall(self): return [(kind,) for kind in self.kinds] if len(self.statements) == 1 else [(3,), (4,)]
            def fetchone(self): return (9,)
        function = Cursor('f')
        self.assertEqual(jdbc._postgres_call(function, 'app.totals', [1, None], None, ['IN', 'OUT']), [{'total': 3}, {'total': 4}])
        self.assertEqual(function.statements[1], ('SELECT * FROM "app"."totals"(%s)', [1]))
        procedure = Cursor('p')
        self.assertEqual(jdbc._postgres_call(procedure, 'totals', [1], 'app'), {'total': 9})
        self.assertEqual(procedure.statements[1], ('CALL "app"."totals"(%s)', [1]))


class PoolTests(unittest.TestCase):
    class Session:
        opened = 0
        def __init__(self): type(self).opened += 1; self.closed_now = False; self.healthy = True
        def pool_ping(self, _ask): return self.healthy
        def close(self): self.closed_now = True

    def setUp(self):
        self.Session.opened = 0
        self.addCleanup(jdbc_pool.close_pools)

    def test_reuse_replacement_and_limit(self):
        pool = jdbc_pool.Pool(0, 2)
        first, reused = pool.borrow(self.Session, 1)
        self.assertFalse(reused)
        pool.give_back(first, True)
        self.assertEqual(pool.borrow(self.Session, 1), (first, True))
        pool.give_back(first, True)
        first.healthy = False
        second, reused = pool.borrow(self.Session, 1)
        self.assertTrue(first.closed_now and not reused)
        pool.borrow(self.Session, 1)
        with self.assertRaises(jdbc_pool.PoolExhausted): pool.borrow(self.Session, .05)
        threading.Timer(.05, pool.give_back, (second, True)).start()
        self.assertEqual(pool.borrow(self.Session, 5), (second, True))

    def test_failed_sign_in_frees_its_place(self):
        pool = jdbc_pool.Pool(0, 1)
        for _ in range(3):
            with self.assertRaises(OSError): pool.borrow(lambda: (_ for _ in ()).throw(OSError('refused')), .05)
        self.assertEqual(pool.used, 0)

    def test_idle_sessions_close(self):
        pool = jdbc_pool.Pool(1, 5)
        sessions = [pool.borrow(self.Session, 1)[0] for _ in range(3)]
        for session in sessions: pool.give_back(session, True)
        self.assertEqual(pool.expired(), [])
        pool.idle = type(pool.idle)((session, at - jdbc_pool.IDLE_SECONDS) for session, at in pool.idle)
        self.assertEqual(pool.expired(), sessions[:2])  # the minimum stays
        pool.idle[0] = (sessions[2], time.monotonic() - jdbc_pool.MAXIMUM_IDLE_SECONDS)
        self.assertEqual(pool.expired(), sessions[2:])

    def test_only_ordinary_statements_keep_their_session(self):
        for statement in ('SELECT a FROM t', 'INSERT INTO t VALUES (1);', 'with x as (select 1) select * from x', 'MERGE INTO t USING s ON 1=1'):
            self.assertTrue(jdbc_pool.reusable('insert', statement), statement)
        for statement in ('SET x=1', "SELECT set_config('a','b',false)", 'SELECT * INTO #t FROM a', 'SELECT GET_LOCK(1,2)', 'SELECT 1; SET x=1', 'SELECT @a:=1', 'CREATE TABLE t(a INT)'):
            self.assertFalse(jdbc_pool.reusable('query', statement), statement)
        self.assertFalse(jdbc_pool.reusable('dynamic', 'SELECT 1'))


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'Requires a JDK')
class JavaSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        cls.folder = tempfile.TemporaryDirectory()
        home = Path(cls.folder.name)
        subprocess.run([shutil.which('javac'), '-encoding', 'UTF-8', '-d', str(home / 'classes'), str(root / 'java-bridge/src/com/mina/bridge/MinaJavaBridge.java')], check=True, capture_output=True, timeout=60)
        subprocess.run([shutil.which('javac'), '-encoding', 'UTF-8', '-d', str(home / 'driver'), str(root / 'backend/tests/fixtures/MiniJdbcDriver.java')], check=True, capture_output=True, timeout=60)
        (home / 'jars').mkdir()
        with ZipFile(home / 'jars/mini.jar', 'w') as jar:
            for item in (home / 'driver').rglob('*.class'): jar.write(item, item.relative_to(home / 'driver').as_posix())
        cls.environment = patch.dict(os.environ, {'MINA_JAVA_BRIDGE_HOME': str(home)})
        cls.environment.start()
        cls.db = {'driver': 'sqlserver', 'url': 'jdbc:mini:x', 'driverClass': 'MiniJdbcDriver', 'driverDirectory': str(home / 'jars')}

    @classmethod
    def tearDownClass(cls):
        jdbc_pool.close_pools()
        cls.environment.stop()
        cls.folder.cleanup()

    def seen(self, connection, sql='SELECT x'):
        session, _, events = execute(connection, {'sql': sql})['rows'][0]['seen'].partition(' ')
        return session, events.split(',')

    def test_one_java_process_serves_many_statements(self):
        pooled = {**self.db, 'maximumPoolSize': 2, 'transactionIsolation': 'READ COMMITTED'}
        first, events = self.seen(pooled)
        self.assertEqual(events, ['SET', 'SELECT'])
        self.assertEqual(execute(pooled, {'operation': 'insert', 'sql': 'INSERT INTO t VALUES (1)'}), {'noOfUpdates': 1, 'rowCount': 1, 'ok': True, 'loadedJars': ['mini.jar']})
        with self.assertRaises(JdbcAdapterError): execute(pooled, {'operation': 'insert', 'sql': 'INSERT FAIL'})
        second, events = self.seen(pooled)
        self.assertEqual(first, second)
        self.assertEqual(events, ['SET', 'SELECT', 'commit', 'INSERT', 'commit', 'rollback', 'SELECT'])
        self.assertNotEqual(self.seen(self.db)[0], self.seen(self.db)[0])  # no pool: a process per statement

    def test_timeouts_and_offset_timestamps(self):
        pooled = {**self.db, 'maximumPoolSize': 1}
        for connection in (self.db, pooled):
            fault(self, 'ActivityTimedOutException', connection, {'sql': 'SELECT TIMEOUT', 'timeout': 2})
        config = {'operation': 'query', 'sql': 'SELECT ?, ?', 'preparedParameters': [{'name': 'a', 'type': 'timestamp'}, {'name': 'b', 'type': 'time'}],
                  'parameters': ['2026-01-02T00:00:00Z', '10:15'], 'ServerTimeZone': 'Asia/Kolkata'}
        self.assertIn('2026-01-02 05:30:00.0,10:15:00', execute(pooled, config)['rows'][0]['seen'])
        del config['ServerTimeZone']
        local = datetime(2026, 1, 2, tzinfo=timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M:%S')
        self.assertIn(local, execute(pooled, config)['rows'][0]['seen'])


class FileFeatureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def run_file(self, operation, **config):
        return file_activity(operation, {key: str(value) if isinstance(value, Path) else value for key, value in config.items()}, None)

    def make(self, name, text='data'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_move_to_another_drive(self):
        failure = OSError(errno.EXDEV, 'Invalid cross-device link')
        real = {name: getattr(os, name) for name in ('replace', 'rename', 'link')}

        def refuse(name):
            # Only the direct move crosses the drives; the staged copy is already there.
            return lambda source, target, *rest, **options: (_ for _ in ()).throw(failure) if 'here' in str(source) else real[name](source, target, *rest, **options)
        for overwrite in (False, True):
            file, folder = self.make('here/a.txt', 'new'), self.make('here/tree/x.txt').parent
            with patch('os.replace', refuse('replace')), patch('os.rename', refuse('rename')), patch('os.link', refuse('link')):
                if overwrite: (self.root / 'there.txt').write_text('old')
                self.run_file('rename', path=file, destination=self.root / 'there.txt', overwrite=overwrite)
                if not overwrite:
                    with self.assertRaises(FileExistsError):
                        self.run_file('rename', path=self.make('here/a.txt'), destination=self.root / 'there.txt')
                self.run_file('rename', path=folder, destination=self.root / 'moved', overwrite=overwrite)
            self.assertEqual((self.root / 'there.txt').read_text(), 'new')
            self.assertEqual((self.root / 'moved/x.txt').read_text(), 'data')
            self.assertFalse(folder.exists())
            self.assertEqual([item.name for item in self.root.iterdir() if item.name.startswith('.mina')], [])

    def test_a_file_goes_into_an_existing_folder(self):
        (self.root / 'done').mkdir()
        self.assertEqual(self.run_file('copy', path=self.make('a.txt'), destination=self.root / 'done')['fileInfo']['fullName'], str((self.root / 'done/a.txt').resolve()))
        with self.assertRaises(FileExistsError): self.run_file('rename', path=self.root / 'a.txt', destination=self.root / 'done')
        self.run_file('rename', path=self.root / 'a.txt', destination=self.root / 'done', overwrite=True)
        self.assertFalse((self.root / 'a.txt').exists())

    def test_wildcards(self):
        for name in ('a.csv', 'b.csv', 'c.txt'): self.make(name)
        with self.assertRaises(NotADirectoryError): self.run_file('copy', path=self.root / '*.csv', destination=self.root / 'out')
        output = self.run_file('copy', path=self.root / '*.csv', destination=self.root / 'out', createDirectories=True)
        self.assertEqual((output['count'], [item['fileName'] for item in output['files']]), (2, ['a.csv', 'b.csv']))
        (self.root / 'out/a.csv').unlink()
        with self.assertRaises(FileExistsError): self.run_file('rename', path=self.root / '*.csv', destination=self.root / 'out')
        self.assertTrue((self.root / 'a.csv').exists())  # nothing was moved before the conflict
        self.assertEqual(self.run_file('delete', path=self.root / '?.csv')['count'], 2)
        with self.assertRaises(FileNotFoundError): self.run_file('delete', path=self.root / '*.csv')
        self.assertFalse(self.run_file('delete', path=self.root / '*.csv', ignoreMissing=True)['deleted'])
        self.assertFalse(self.run_file('delete', path=self.root / 'none' / '*.csv', ignoreMissing=True)['deleted'])
        self.assertTrue((self.root / 'c.txt').exists())

    def test_write_text_settings(self):
        path = self.root / 'a.txt'
        for encoding in ('utf-16', 'utf-8-sig', 'utf-32'):
            path.unlink(missing_ok=True)
            for text in ('one', 'two'): self.run_file('write', path=path, textContent=text, encoding=encoding, append=True)
            self.assertEqual(self.run_file('read', path=path, encoding=encoding)['textContent'], 'onetwo')
        for endings, expected in (('LF', b'a\nb\nc'), ('CRLF', b'a\r\nb\r\nc'), ('As mapped', b'a\nb\r\nc')):
            output = self.run_file('write', path=path, textContent='a\nb\r\nc', lineEndings=endings, overwrite=True)
            self.assertEqual((path.read_bytes(), output['bytesWritten']), (expected, len(expected)))
        with self.assertRaisesRegex(ValueError, 'cannot write'): self.run_file('write', path=path, textContent='\u20ac', encoding='latin-1', overwrite=True)

    def test_list_by_time(self):
        old = self.make('old.txt'); self.make('new.txt')
        os.utime(old, (1_700_000_000,) * 2)
        limit = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        names = lambda **config: [item['fileName'] for item in self.run_file('list', path=self.root, **config)['files']]
        self.assertEqual((names(modifiedBefore=limit), names(modifiedAfter=limit)), (['old.txt'], ['new.txt']))
        with self.assertRaisesRegex(ValueError, 'ISO date'): names(modifiedAfter='yesterday')

    def test_wait_for_a_file(self):
        path = self.root / 'a.txt'
        threading.Timer(.15, path.write_text, ('x',)).start()
        output = self.run_file('wait', path=self.root / '*.txt', timeoutSeconds=5, pollInterval=.1, stableSeconds=.3)
        self.assertEqual((output['completed'], Path(output['path']).name, output['fileInfo']['size']), (True, 'a.txt', 1))
        self.assertGreaterEqual(output['waitedSeconds'], .3)
        threading.Timer(.15, path.write_text, ('longer',)).start()
        self.assertTrue(self.run_file('wait', path=path, waitFor='Changed', timeoutSeconds=5, pollInterval=.1)['completed'])
        self.assertFalse(self.run_file('wait', path=path, waitFor='Deleted', timeoutSeconds=.1, failOnTimeout=False)['completed'])
        with self.assertRaises(FileWaitTimeoutError): self.run_file('wait', path=self.root / 'none', timeoutSeconds=0)
        stopped = threading.Event(); stopped.set()
        with self.assertRaises(InterruptedError): file_activity('wait', {'path': str(path)}, None, cancel=stopped)

    def test_poller_waits_until_a_file_is_complete(self):
        config = {'path': str(self.root), 'eventType': 'Any', 'stableSeconds': 30}
        def poll(seen):
            output, seen = file_poll_events(file_activity('poll', config, None), config, seen)
            return [item['eventType'] for item in output['files']], seen
        path = self.make('a.txt')
        os.utime(path, (time.time() - 100,) * 2)
        events, seen = poll({})
        self.assertEqual(events, ['Created'])
        path.write_text('growing')
        events, seen = poll(seen)
        self.assertEqual(events, [])
        os.utime(path, (time.time() - 60,) * 2)
        events, seen = poll(seen)
        self.assertEqual(events, ['Modified'])
        self.make('b.txt')
        for expected in ([], []):
            events, seen = poll(seen)
            self.assertEqual(events, expected)

    def test_poller_moves_and_deletes_processed_files(self):
        def event(*names): return {'files': [{'fullName': str(self.make(name)), 'eventType': 'Created'} for name in names]}
        move = {'postAction': 'Move', 'moveTo': str(self.root / 'done'), 'failedMoveTo': str(self.root / 'failed')}
        self.assertEqual(file_poll_finish(event('in/a.txt'), move, True), [])
        self.assertEqual(file_poll_finish(event('in/a.txt'), move, True), [])  # the same name again
        self.assertEqual(len(list((self.root / 'done').glob('a*.txt'))), 2)
        file_poll_finish(event('in/b.txt'), move, False)
        self.assertTrue((self.root / 'failed/b.txt').exists())
        file_poll_finish(event('in/c.txt'), {'postAction': 'Delete'}, False)
        self.assertTrue((self.root / 'in/c.txt').exists())  # stays for the next attempt
        file_poll_finish(event('in/c.txt'), {'postAction': 'Delete'}, True)
        self.assertEqual(list((self.root / 'in').iterdir()), [])
        self.assertEqual(len(file_poll_finish(event('in/d.txt'), {'postAction': 'Move'}, True)), 1)

    def test_poller_post_action_in_run_debug_and_engine_python(self):
        from fastapi.testclient import TestClient
        from app.main import app
        from app.models import Project
        from app.raw_python import engine_python_files
        from test_continuous_connectors import ContinuousConnectorTests, file_starter
        script = ("import asyncio, sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\nfrom application.main import run_application\n"
                  "async def check():\n    job = asyncio.create_task(run_application('local'))\n    for _ in range(200):\n"
                  "        if Path(sys.argv[2]).exists(): break\n        await asyncio.sleep(.03)\n    job.cancel()\n    await asyncio.gather(job, return_exceptions=True)\nasyncio.run(check())\n")
        for mode in ('run', 'debug', 'engine'):
            with self.subTest(mode=mode):
                inbox, done = self.root / mode, self.root / f'{mode}-done'
                self.make(f'{mode}/order.txt')
                document = file_starter(inbox, self.root / f'{mode}.log')
                document['tasks'][0]['activities'][0]['config'].update(postAction='Move', moveTo=str(done))
                if mode == 'engine':
                    ContinuousConnectorTests.check_archive(self, self.root, engine_python_files(document, {'local': []}), script, done / 'order.txt')
                else:
                    project = Project.model_validate(document)
                    with patch('app.main.get_project', return_value=project), TestClient(app) as client:
                        state = client.post(f'/api/projects/{project.id}/{mode}', json={'environment': 'local', 'breakpoints': []}).json()
                        try:
                            deadline = time.monotonic() + 5
                            while not (done / 'order.txt').exists() and time.monotonic() < deadline: time.sleep(.03)
                        finally:
                            if mode == 'debug': client.post(f"/api/debug/{state['sessionId']}/action", json={'action': 'stop'})
                            else: client.post(f'/api/projects/{project.id}/runtime/stop')
                self.assertTrue((done / 'order.txt').exists())
                self.assertFalse((inbox / 'order.txt').exists())

    def test_batch_readers_accept_single_byte_encodings(self):
        path = self.root / 'a.csv'
        path.write_bytes('name\nCaf\u00e9;\u20ac5\n'.encode('cp1252'))
        rows = lambda operation, **config: read_file_batch(operation, {'path': str(path), **config}, {}, 'x')['records']
        self.assertEqual(rows('read_batch_text', encoding='windows-1252'), ['name', 'Caf\u00e9;\u20ac5'])
        self.assertEqual(rows('read_batch_delimited', encoding='cp1252', delimiter=';')[1], ['Caf\u00e9', '\u20ac5'])
        with self.assertRaisesRegex(ValueError, 'require UTF-8'): rows('read_batch_text')
        with self.assertRaisesRegex(ValueError, 'single-byte'): rows('read_batch_text', encoding='utf-16')


if __name__ == '__main__':
    unittest.main()
