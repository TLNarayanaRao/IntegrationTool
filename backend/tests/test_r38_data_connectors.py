"""Round 38: text around mapped fields, single records, database addresses and Snowflake records."""
import csv
import sys
import tempfile
import types
import unittest
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from app import jdbc, snowflake
from app.data_formats import execute_format
from app.mapper import execute as compose


class TextAroundFields(unittest.TestCase):
    DATA = {'input': {'n': 5, 's': 'Bob', 'yes': True, 'none': None, 'd': date(2026, 1, 2), 'a': Decimal('1.10'), 'o': {'k': 1},
                      'rows': [{'id': 1, 'x': None}, {'id': 2, 'x': 'b'}]}, 'last': {}, 'activities': {}, 'vars': {}, 'properties': {}}

    def test_datacompose_reads_text_like_the_input_tab(self):
        from app.main import runtime
        for source, expected in {
            'Hello ${input.s}': 'Hello Bob', '${input.s}-${input.n}': 'Bob-5', '${input.s}.txt': 'Bob.txt', '/in/${input.s}/${input.n}': '/in/Bob/5',
            '${input.s} ${input.missing}!': 'Bob !', '${input.yes} ${input.a} ${input.o}': 'true 1.10 {"k":1}',
        }.items():
            with self.subTest(source):
                self.assertEqual(compose(self.DATA, [{'target': 'r', 'source': source}]), {'r': expected})
                self.assertEqual(runtime.input_mapping_source(source, self.DATA), (True, expected))
        self.assertEqual(compose(self.DATA, [{'target': 'r', 'source': 'on ${input.d}'}]), {'r': 'on 2026-01-02'})

    def test_single_fields_and_constants_are_unchanged(self):
        for source, expected in {'${input.n}': 5, '"Hello ${input.s}"': 'Hello ${input.s}', 'concat(${input.s}, "!")': 'Bob!'}.items():
            self.assertEqual(compose(self.DATA, [{'target': 'r', 'source': source}]), {'r': expected})

    def test_conditions_and_loops_do_not_take_text(self):
        # Text such as "5 ~ 9" is not empty, so it would count as true.
        for condition in ('${input.n} ~ 9', '${input.s} contains x'):
            self.assertEqual(compose(self.DATA, [{'target': 'r', 'operator': 'if', 'condition': condition, 'source': '1'}]), {})
        self.assertFalse(compose(self.DATA, [{'target': 'o', 'operator': 'for-each', 'source': 'x ${input.s}'}, {'target': 'o.a', 'source': '1'}]).get('o'))
        self.assertEqual(compose(self.DATA, [{'target': 'r', 'operator': 'when-otherwise', 'condition': '${input.n} > 9', 'source': 'a ${input.s}',
                                              'otherwise': 'b ${input.s}'}]), {'r': 'b Bob'})

    def test_inside_a_loop(self):
        rules = [{'target': 'o', 'operator': 'for-each', 'source': '${input.rows}'}, {'target': 'o.t', 'source': 'No ${input.rows.id}: ${input.rows.x}'}]
        for options in ({}, {'inputMappingSemantics': True}):
            self.assertEqual(compose(self.DATA, rules, options), {'o': [{'t': 'No 1: '}, {'t': 'No 2: b'}]})


class SingleRecords(unittest.TestCase):
    def test_a_batch_with_one_record_from_xml(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            connection = {'driver': 'sqlite', 'url': str(Path(folder) / 'a.db')}
            jdbc.execute(connection, {'operation': 'dynamic', 'sql': 'CREATE TABLE t(id INTEGER, at TEXT)'})
            parsed = execute_format('xml', 'parse', {'inputSource': 'String'}, '<r><o><id>7</id></o></r>')
            result = jdbc.execute(connection, {'operation': 'insert', 'sql': 'INSERT INTO t(id) VALUES(:id)', 'batchUpdate': True, 'records': parsed['r']['o']})
            self.assertEqual(result['noOfUpdates'], 1)
            jdbc.execute(connection, {'operation': 'update', 'sql': 'UPDATE t SET at=:t', 'parameters': {'t': time(3, 4)}})
            self.assertEqual(jdbc.execute(connection, {'operation': 'query', 'sql': 'SELECT * FROM t'})['rows'], [{'id': 7, 'at': '03:04:00'}])

    def test_xml_refuses_a_list_as_its_root(self):
        with self.assertRaisesRegex(Exception, "element 'root' holds one value, but it received a list of 2"):
            execute_format('xml', 'render', {}, [{'a': 1}, {'a': 2}])
        self.assertIn('<a>1</a><a>2</a>', execute_format('xml', 'render', {}, {'o': {'a': [1, 2]}})['xmlString'])


class DatabaseAddresses(unittest.TestCase):
    def test_oracle_sid(self):
        module = types.SimpleNamespace(makedsn=lambda host, port, **names: (host, port, names))
        self.assertEqual(jdbc._oracle_dsn({'url': 'jdbc:oracle:thin:@db1:1522:ORCL'}, module), ('db1', 1522, {'sid': 'ORCL'}))
        self.assertEqual(jdbc._oracle_dsn({'url': 'jdbc:oracle:thin:@db1:1522/svc'}, module), 'db1:1522/svc')

    def test_sql_server_instance_with_a_port(self):
        text = jdbc._sqlserver_connection_string({'url': 'jdbc:sqlserver://db1\\INST:1435;databaseName=x', 'odbcDriver': 'D'}, ['D'])
        self.assertIn('db1,1435', text)
        self.assertNotIn('INST', text)

    def connect(self, url, down=(), code=2003, **config):
        calls = []

        class OperationalError(Exception):
            pass

        def connect(host, port, **options):
            calls.append((host, port, options['user'], options['database']))
            if host in down: raise OperationalError(code, 'no')
            return types.SimpleNamespace(host=host, _sock=None)
        module = types.SimpleNamespace(connect=connect, err=types.SimpleNamespace(OperationalError=OperationalError))
        with patch.dict(sys.modules, {'pymysql': module}):
            try: jdbc._connect_mysql({'url': url, 'sslMode': 'DISABLED', **config})
            except OperationalError: calls.append('failed')
        return calls

    def test_mysql_goes_on_to_the_next_server(self):
        url = 'jdbc:mysql://u:p@h1:3307,h2/db?x=1'
        self.assertEqual(self.connect(url), [('h1', 3307, 'u', 'db')])
        self.assertEqual(self.connect(url, down=['h1']), [('h1', 3307, 'u', 'db'), ('h2', 3306, 'u', 'db')])
        self.assertEqual(self.connect(url, down=['h1', 'h2'])[-1], 'failed')
        self.assertEqual(self.connect(url, down=['h1'], code=1045), [('h1', 3307, 'u', 'db'), 'failed'])
        self.assertEqual(self.connect('jdbc:mysql:loadbalance://h1:3307/db', username='v'), [('h1', 3307, 'v', 'db')])
        self.assertEqual(self.connect('', host='h9', port='3310', database='z'), [('h9', 3310, '', 'z')])


class SnowflakeRecords(unittest.TestCase):
    def run_records(self, operation, records, **config):
        calls, loaded = [], []

        class Cursor:
            description, rowcount = None, 1
            def execute(self, sql, values=None):
                calls.append((sql, values))
                if sql.startswith('PUT'):
                    with open(sql.split("'")[1].removeprefix('file://'), encoding='utf-8', newline='') as file: loaded.extend(csv.reader(file))
            def executemany(self, sql, values): calls.append((sql, values))
            def close(self): pass
        connection = types.SimpleNamespace(cursor=Cursor, commit=lambda: None, close=lambda: None, autocommit=lambda value: None, rollback=lambda: None)
        with patch.object(snowflake, 'connect', return_value=connection):
            snowflake.execute({}, {'operation': operation, 'tableName': 'T', 'records': records, **config}, None)
        return loaded or calls

    def test_insert_takes_the_fields_of_every_record(self):
        sql, values = self.run_records('insert', [{'id': 1}, {'id': 2, 'o': {'a': Decimal('1.10')}, 'l': [1, 2]}])[0]
        self.assertEqual(sql, 'INSERT INTO "T" ("id","o","l") VALUES (%s,%s,%s)')
        self.assertEqual(values, [[1, None, None], [2, '{"a":1.10}', '[1,2]']])

    def test_update_changes_only_the_fields_of_each_record(self):
        calls = self.run_records('update', [{'id': 1, 'name': 'a'}, {'id': 2, 'city': ''}, {'id': 3}], parameterColumns='id', interpretEmptyStringAsNull=True)
        self.assertEqual(calls, [('UPDATE "T" SET "name"=%s WHERE "id"=%s', ['a', 1]), ('UPDATE "T" SET "city"=%s WHERE "id"=%s', [None, 2])])

    def test_merge_keeps_absent_fields(self):
        calls = self.run_records('insert', [{'id': 1, 'name': ''}, {'id': 2, 'city': 'x'}], merge=True, batchSize=1, mergeOnColumns='id', interpretEmptyStringAsNull=True)
        self.assertEqual([values for _, values in calls], [[1, None], [2, 'x']])
        self.assertNotIn('name', calls[1][0])

    def test_bulk_load_writes_every_field(self):
        self.assertEqual(self.run_records('bulk_load', [{'id': 1}, {'id': 2, 'o': {'a': 1}}]), [['id', 'o'], ['1', ''], ['2', '{"a":1}']])


if __name__ == '__main__':
    unittest.main()
