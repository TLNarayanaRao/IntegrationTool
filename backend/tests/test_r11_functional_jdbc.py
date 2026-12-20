"""JDBC fault types and the MySQL/MariaDB activity Timeout (final review round 11).

* ``JDBCConnectionException`` (MySQL TLS faults) is offered by Build Catch; the
  connection layer re-wrapped it as ``JDBCConnectionNotFoundException``, so the
  generated Catch never fired.
* The activity Timeout had no effect on MySQL/MariaDB: only the connection's
  read timeout applied. PyMySQL re-applies ``_read_timeout`` before every server
  reply, so the activity Timeout now bounds the statement's wait and a timeout
  is reported as ``ActivityTimedOutException``.

No database server is contacted: PyMySQL is replaced by a fake module.
"""
from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

from app import jdbc
from app.jdbc import JdbcAdapterError


class _PlainConnection:
    """A PyMySQL connection whose socket is not TLS (the server offered no TLS)."""
    host = 'db.invalid'
    _sock = None

    def close(self):
        pass


def _fake_pymysql(connection_factory):
    module = types.ModuleType('pymysql')
    module.connect = lambda **_options: connection_factory()
    return module


class JdbcConnectionFaultType(unittest.TestCase):
    def test_mysql_tls_requirement_keeps_the_catchable_fault_type(self):
        with mock.patch.dict(sys.modules, {'pymysql': _fake_pymysql(_PlainConnection)}):
            with self.assertRaises(JdbcAdapterError) as raised:
                jdbc.connect({'driver': 'mysql', 'host': 'db.invalid', 'sslMode': 'REQUIRED'})
        self.assertEqual(raised.exception.fault_type, 'JDBCConnectionException')
        self.assertIn('requires TLS', str(raised.exception))

    def test_unsupported_ssl_mode_keeps_the_catchable_fault_type(self):
        with mock.patch.dict(sys.modules, {'pymysql': _fake_pymysql(_PlainConnection)}):
            with self.assertRaises(JdbcAdapterError) as raised:
                jdbc.connect({'driver': 'mariadb', 'host': 'db.invalid', 'sslMode': 'sometimes'})
        self.assertEqual(raised.exception.fault_type, 'JDBCConnectionException')

    def test_other_connect_failures_are_still_connection_not_found(self):
        def refuse():
            raise ConnectionRefusedError('refused')
        with mock.patch.dict(sys.modules, {'pymysql': _fake_pymysql(refuse)}):
            with self.assertRaises(JdbcAdapterError) as raised:
                jdbc.connect({'driver': 'mysql', 'host': 'db.invalid', 'sslMode': 'DISABLED'})
        self.assertEqual(raised.exception.fault_type, 'JDBCConnectionNotFoundException')


class _OperationalError(Exception):
    pass


class _TimingCursor:
    description = None
    rowcount = 0
    lastrowid = None

    def __init__(self, connection):
        self.connection = connection

    def execute(self, _sql, _parameters=()):
        self.connection.seen_timeouts.append(self.connection._read_timeout)
        if self.connection.slow:
            # What PyMySQL raises when the socket read times out.
            try:
                raise TimeoutError('timed out')
            except TimeoutError as error:
                raise _OperationalError(2013, f'Lost connection to MySQL server during query ({error})')

    def close(self):
        pass


class _TimingConnection:
    def __init__(self, slow):
        self.slow = slow
        self._read_timeout = 30
        self.seen_timeouts = []

    def cursor(self):
        return _TimingCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class MySqlActivityTimeout(unittest.TestCase):
    def run_statement(self, connection, timeout):
        return jdbc.execute({'driver': 'mysql'}, {'operation': 'update', 'sql': 'update t set a = 1', 'timeout': timeout},
                            connection=connection)

    def test_activity_timeout_bounds_the_statement_and_is_restored(self):
        connection = _TimingConnection(slow=False)
        self.run_statement(connection, 5)
        self.assertEqual(connection.seen_timeouts, [5])
        self.assertEqual(connection._read_timeout, 30)

    def test_no_activity_timeout_keeps_the_connection_read_timeout(self):
        connection = _TimingConnection(slow=False)
        self.run_statement(connection, 0)
        self.assertEqual(connection.seen_timeouts, [30])

    def test_expired_statement_raises_activity_timed_out(self):
        connection = _TimingConnection(slow=True)
        with self.assertRaises(JdbcAdapterError) as raised:
            self.run_statement(connection, 2)
        self.assertEqual(raised.exception.fault_type, 'ActivityTimedOutException')
        self.assertEqual(connection._read_timeout, 30)


if __name__ == '__main__':
    unittest.main()
