"""Round 37: lists in IN (...), exact and dated database parameters, parser headers, mapping paths, mock SAP listeners."""
import asyncio
import copy
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from app import jdbc, snowflake
from app.data_formats import execute_format
from app.mapper import execute as compose
from app.models import Project
from app.sql_bindings import SQL_BIND_TOKENS, expand_in_lists


class InLists(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.connection = {'driver': 'sqlite', 'url': str(Path(folder.name) / 'a.db')}
        db = sqlite3.connect(self.connection['url'])
        db.execute('CREATE TABLE t(id INTEGER, name TEXT)')
        db.executemany('INSERT INTO t VALUES(?,?)', [(1, 'a'), (2, 'b'), (3, "c'")])
        db.commit()
        db.close()

    def names(self, sql, operation='query', **config):
        result = jdbc.execute(self.connection, {'operation': operation, 'sql': sql, **config})
        return [row['name'] for row in result['rows']] if 'rows' in result else result['noOfUpdates']

    def test_named(self):
        sql = 'SELECT name FROM t WHERE id IN (:ids) AND name <> :other ORDER BY id'
        self.assertEqual(self.names(sql, parameters={'ids': [1, 3], 'other': 'x'}), ['a', "c'"])
        typed = [{'name': 'other', 'type': 'string'}, {'name': 'ids', 'type': 'integer'}]
        self.assertEqual(self.names(sql, parameters={'ids': ['1', 3], 'other': 'x'}, preparedParameters=typed), ['a', "c'"])
        self.assertEqual(self.names(sql, parameters={'ids': [], 'other': 'x'}, preparedParameters=typed), [])
        self.assertEqual(self.names(sql, parameters={'ids': 2, 'other': 'x'}), ['b'])

    def test_positional(self):
        sql = 'SELECT name FROM t WHERE name <> ? AND id in ( ? ) AND id < ? ORDER BY id'
        self.assertEqual(self.names(sql, parameters=['b', [1, 2, 3], 3]), ['a'])
        typed = [{'name': 'n', 'type': 'string'}, {'name': 'ids', 'type': 'integer'}, {'name': 'top', 'type': 'integer'}]
        self.assertEqual(self.names(sql, parameters={'ids': [1, 2, 3], 'top': 3, 'n': 'b'}, preparedParameters=typed), ['a'])
        self.assertEqual(self.names(sql, parameters=[{'value': 'b'}, {'value': [1, 2], 'type': 'integer'}, {'value': 9}]), ['a'])

    def test_writes_and_a_mixed_list(self):
        self.assertEqual(self.names('UPDATE t SET name=:n WHERE id IN (99, :ids)', 'update', parameters={'n': 'z', 'ids': [1, 2]}), 2)
        self.assertEqual(self.names('DELETE FROM t WHERE id IN (:ids)', 'delete', parameters={'ids': [1, 2]}), 2)

    def test_not_in_needs_values(self):
        with self.assertRaisesRegex(jdbc.JdbcAdapterError, 'NOT IN .:ids. is empty'):
            self.names('SELECT name FROM t WHERE id NOT IN (:ids)', parameters={'ids': []})
        self.assertEqual(self.names('SELECT name FROM t WHERE id NOT IN (:ids)', parameters={'ids': [1, 2]}), ["c'"])

    def test_other_lists_and_used_names_stay(self):
        sql = "SELECT ':ids IN (:ids)', x FROM t WHERE a = ANY(:ids) AND b IN (:ids) AND c = :ids_1"
        text, values, _ = expand_in_lists(sql, {'ids': [7, 8], 'ids_1': 5})
        self.assertEqual(text, "SELECT ':ids IN (:ids)', x FROM t WHERE a = ANY(:ids) AND b IN (:ids_1_, :ids_2) AND c = :ids_1")
        self.assertEqual(values, {'ids': [7, 8], 'ids_1_': 7, 'ids_2': 8, 'ids_1': 5})
        same = {'tags': ['a']}
        self.assertIs(expand_in_lists('SELECT 1 WHERE t && :tags', same)[1], same)

    def test_snowflake(self):
        self.assertEqual(snowflake._query_bindings('SELECT 1 WHERE a IN (:ids) AND v:ids = :n', {'ids': [1, 2], 'n': 3}),
                         ('SELECT 1 WHERE a IN (%s, %s) AND v:ids = %s', [1, 2, 3]))

    def test_an_escape_character_does_not_open_a_text(self):
        sql = r"SELECT 1 WHERE a LIKE :p ESCAPE '\' AND b = :b AND c = 'x'"
        self.assertEqual([token.group('name') for token in SQL_BIND_TOKENS.finditer(sql) if token.group('name')], ['p', 'b'])
        self.assertEqual(self.names(r"SELECT name FROM t WHERE name LIKE :p ESCAPE '\' AND id = :i AND name <> 'q'", parameters={'p': 'a%', 'i': 1}), ['a'])


class Cursor:
    description, rowcount, lastrowid = None, 1, None

    def __init__(self): self.calls, self.sizes = [], []
    def execute(self, sql, values=None): self.calls.append((sql, values))
    def executemany(self, sql, values): self.calls.append((sql, values))
    def setinputsizes(self, *sizes, **named): self.sizes.append(named or sizes)
    def close(self): pass


class DatabaseTypes(unittest.TestCase):
    TYPES = [{'name': 'd', 'type': 'date'}, {'name': 't', 'type': 'timestamp'}]

    def oracle(self, sql, **config):
        cursor = Cursor()
        connection = types.SimpleNamespace(cursor=lambda: cursor, commit=lambda: None, rollback=lambda: None, close=lambda: None)
        with patch.object(jdbc, 'connect', return_value=connection), \
                patch.dict(sys.modules, {'oracledb': types.SimpleNamespace(DB_TYPE_TIMESTAMP='TS')}):
            jdbc.execute({'driver': 'oracle', 'connectionMode': 'python'}, {'operation': 'insert', 'sql': sql, 'preparedParameters': self.TYPES, **config})
        return cursor

    def test_oracle_gets_dates_not_text(self):
        cursor = self.oracle('INSERT INTO x VALUES(:d,:t)', parameters={'d': '2026-01-02', 't': '2026-01-02T03:04:05'})
        self.assertEqual(cursor.calls[0][1], {'d': datetime(2026, 1, 2), 't': datetime(2026, 1, 2, 3, 4, 5)})
        self.assertEqual(cursor.sizes, [])
        cursor = self.oracle('INSERT INTO x VALUES(:d,:t)', batchUpdate=True, records=[
            {'d': '2026-01-02', 't': None}, {'d': None, 't': '2026-01-02T03:04:05.250'}])
        self.assertEqual(cursor.calls[0][1][1], {'d': None, 't': datetime(2026, 1, 2, 3, 4, 5, 250000)})
        self.assertEqual(cursor.sizes, [{'t': 'TS'}])
        self.assertEqual(self.oracle('INSERT INTO x VALUES(?,?)', parameters=['2026-01-02', '2026-01-02T03:04:05.5']).sizes, [(None, 'TS')])

    def test_oracle_text_that_the_statement_converts_stays_text(self):
        values = {'d': '2026-01-02', 't': '2026-01-02T03:04:05'}
        self.assertEqual(self.oracle("INSERT INTO x VALUES(TO_DATE(:d,'YYYY-MM-DD'),:t)", parameters=values).calls[0][1], values)
        self.assertEqual(self.oracle('INSERT INTO x VALUES(:d,:t)', parameters={'d': '02-JAN-26', 't': None}).calls[0][1], {'d': '02-JAN-26', 't': None})

    def test_oracle_time_zones(self):
        values = {'d': None, 't': '2026-01-02T03:04:05Z'}
        with self.assertRaisesRegex(jdbc.JdbcAdapterError, 'Database server time zone'):
            self.oracle('INSERT INTO x VALUES(:d,:t)', parameters=values)
        cursor = self.oracle('INSERT INTO x VALUES(:d,:t)', parameters=values, ServerTimeZone='+02:00')
        self.assertEqual(cursor.calls[0][1]['t'], datetime(2026, 1, 2, 5, 4, 5))

    def test_decimals_keep_every_digit(self):
        for driver in ('db2', 'databricks', 'snowflake', 'oracle', 'postgresql', 'mysql', 'sqlserver'):
            self.assertEqual(jdbc._coerce_parameter('12345678901234567.89', 'decimal', driver), Decimal('12345678901234567.89'), driver)

    def test_db2_receives_exact_text(self):
        self.assertEqual(jdbc._json_text({'a': Decimal('1E+3'), 'b': Decimal('0.10'), 'c': 1}, 'db2'), {'a': '1000', 'b': '0.10', 'c': 1})
        self.assertEqual(jdbc._json_text([Decimal('0.10')], 'oracle'), [Decimal('0.10')])

    def test_a_date_with_a_time_fits_a_postgresql_date(self):
        for value in ('2026-01-02', '2026-01-02T03:04:05', datetime(2026, 1, 2, 3), date(2026, 1, 2)):
            self.assertEqual(jdbc._coerce_parameter(value, 'date', 'postgresql'), date(2026, 1, 2))
        with self.assertRaises(jdbc.JdbcAdapterError):
            jdbc._coerce_parameter('soon', 'date', 'postgresql')


class ParseHeaders(unittest.TestCase):
    def parse(self, text, **config):
        return execute_format('flat', 'parse', {'inputSource': 'String', **config}, text)['records']

    def test_a_separator_at_the_end_of_every_line(self):
        self.assertEqual(self.parse('id,name,\n1,x,\n2,y,\n'), [{'id': '1', 'name': 'x'}, {'id': '2', 'name': 'y'}])

    def test_a_missing_name_is_located(self):
        with self.assertRaisesRegex(Exception, r'must not be empty \(column 2\)'):
            self.parse('id,,name\n1,x,y\n')
        with self.assertRaisesRegex(Exception, r'must not be empty \(column 3\)'):
            self.parse('id,name,\n1,x,\n', strictColumns='true')

    def test_one_part_after_the_other(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.csv'
            path.write_text('id,name,\n' + ''.join(f'{n},x,\n' for n in range(5)), encoding='utf-8')
            cursors, seen = {}, []
            for _ in range(3):
                result = execute_format('flat', 'parse', {'inputSource': 'File', 'fileName': str(path), 'noOfRecords': 2}, '', cursors, 'p')
                seen += [record['id'] for record in result['records']]
            self.assertEqual(seen, ['0', '1', '2', '3', '4'])


class MappingPaths(unittest.TestCase):
    ORDERS = {'orders': [{'id': 1, 'lines': [{'p': '1.10'}, {'p': '5'}]}, {'id': 2, 'lines': []}, {'id': 3, 'lines': [{'p': '0.30'}]}, {'id': 4}]}

    def value(self, source, data=None):
        return compose({'input': data or self.ORDERS, 'last': {}, 'activities': {}}, [{'target': 'r', 'source': source}]).get('r')

    def test_star_means_every_item(self):
        self.assertEqual(self.value('${input.orders[*].id}'), [1, 2, 3, 4])
        self.assertEqual(self.value('${input.orders[1].lines[*].p}'), ['1.10', '5'])
        self.assertEqual(self.value('count(${input.orders[*]})'), 4)

    def test_star_and_last_in_input_and_configuration(self):
        from app.main import runtime
        context = {'input': self.ORDERS, 'last': {}, 'activities': {'P': {'output': self.ORDERS}}, 'vars': {}, 'properties': {}}
        for source, expected in (('${input.orders[*].id}', [1, 2, 3, 4]), ('${P.orders[*].id}', [1, 2, 3, 4]), ('${P.orders[-1].id}', 4), ('${P.orders[1].id}', 1)):
            with self.subTest(source):
                self.assertEqual(runtime.resolve({'x': source}, context), {'x': expected})
                self.assertEqual(runtime.input_mapping_source(source, context), (True, expected))
        rows = compose(context, [{'target': 'o', 'operator': 'for-each', 'source': '${input.orders[*]}'}, {'target': 'o.n', 'source': '${input.orders[*].id}'}])
        self.assertEqual(rows['o'], [{'n': 1}, {'n': 2}, {'n': 3}, {'n': 4}])

    def test_a_constant_of_several_lines_and_a_windows_path(self):
        from app.main import runtime
        context = {'input': {'x': 'y'}, 'last': {}, 'activities': {}, 'vars': {}, 'properties': {}}
        for source, expected in (('"id,name\n1,\\"A\\"\r\n"', 'id,name\n1,"A"\r\n'), ("'a\nb'", 'a\nb'), ('"C:\\Users\\me"', 'C:\\Users\\me'),
                                 ('concat("a\nb", ${input.x})', 'a\nby'), ('"plain\\n"', 'plain\n')):
            with self.subTest(source):
                self.assertEqual(runtime.input_mapping_source(source, context), (True, expected))
                self.assertEqual(runtime.resolve({'t': source}, context), {'t': expected})
                self.assertEqual(compose(context, [{'target': 'r', 'source': source}]), {'r': expected})

    def test_an_export_accepts_the_same_constants(self):
        from app.raw_python import validate_export_mappings
        rules = [{'target': 'r', 'source': '"a\nb"'}, {'target': 's', 'source': 'sum(${P.orders[*].id})'}]
        validate_export_mappings({'tasks': [{'id': 't', 'name': 'T', 'activities': [{'id': 'm', 'name': 'M', 'type': 'mapper', 'config': {'mappings': rules}}]}]})

    def test_totals_over_the_lines_of_all_orders(self):
        self.assertEqual({name: float(self.value(f'{name}(${{input.orders.lines.p}})')) for name in ('sum', 'min', 'max')}, {'sum': 6.4, 'min': 0.3, 'max': 5.0})
        self.assertAlmostEqual(float(self.value('avg(${input.orders.lines.p})')), 6.4 / 3)

    def test_a_missing_number_is_still_named(self):
        data = copy.deepcopy(self.ORDERS)
        data['orders'][0]['lines'].append({'q': 1})
        with self.assertRaisesRegex(ValueError, 'missing or empty'):
            self.value('sum(${input.orders.lines.p})', data)


class MockSapListener(unittest.TestCase):
    def test_a_mock_listener_does_not_run_flat_out(self):
        from app import main
        item = Project.model_validate({'id': 'r37-sap', 'name': 'r37-sap', 'active_environment': 'local', 'properties': {'local': []},
            'resources': [{'id': 's', 'type': 'sap', 'name': 'S', 'config': {'mode': 'mock', 'programId': 'R37', 'gatewayHost': 'h', 'maxConcurrentIdocs': 2}}],
            'tasks': [{'id': 't', 'name': 'T', 'kind': 'starter', 'activities': [{'id': 'in', 'type': 'sap', 'name': 'In', 'position': {'x': 0, 'y': 0},
                       'config': {'operation': 'idoc_listener', 'resourceId': 's'}}], 'transitions': []}]})
        runs, original = [], main.runtime.run

        async def counted(*args, **options):
            runs.append(1)
            return await original(*args, **options)

        async def listen():
            loop = asyncio.create_task(main._continuous_sap_event_loop(item, item.tasks[0], item.tasks[0].activities[0], 'local'))
            await asyncio.sleep(1)
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
        with patch.object(main.runtime, 'run', counted):
            asyncio.run(listen())
        self.assertGreater(len(runs), 1)
        self.assertLess(len(runs), 30)


if __name__ == '__main__':
    unittest.main()
