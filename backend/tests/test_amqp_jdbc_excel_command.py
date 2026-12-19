import asyncio
import os
import sys
import types
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from app import amqp
from app.jdbc import (
    JdbcAdapterError, _connection_url, _databricks_settings, _db2_connection_string,
    _java_driver_class, _java_jdbc_url, _normalize_sql, _parameters, _sqlserver_connection_string, _uses_java, execute as jdbc_execute,
    metadata as jdbc_metadata,
)
from app.models import Activity, SharedResource
from app.runtime import WorkflowRuntime


class AmqpJdbcExcelCommandTests(unittest.TestCase):
    def test_positional_object_bindings_follow_prepared_parameter_order(self):
        definitions = [{'name': 'id', 'type': 'integer'}, {'name': 'name', 'type': 'string'}]
        statement = {'operation': 'insert', 'sql': 'INSERT INTO orders VALUES (?, ?) /* ? */',
                     'preparedParameters': definitions}
        with tempfile.TemporaryDirectory() as folder:
            connection = {'driver': 'sqlite', 'url': str(Path(folder) / 'orders.db')}
            jdbc_execute(connection, {'sql': 'CREATE TABLE orders (id INTEGER, name TEXT)'})
            jdbc_execute(connection, {**statement, 'parameters': {'name': 'Ada', 'id': '1'}})
            jdbc_execute(connection, {**statement, 'batchUpdate': True, 'records': [
                {'name': 'Jo', 'id': '2'}, {'id': '3', 'name': 'Amir'},
            ]})
            with self.assertRaisesRegex(JdbcAdapterError, 'each declared parameter'):
                jdbc_execute(connection, {**statement, 'batchUpdate': True, 'records': [
                    {'id': 4, 'name': 'Pending'}, {'id': 5},
                ]})
            self.assertEqual(jdbc_execute(connection, {'sql': 'SELECT * FROM orders ORDER BY id'})['rows'],
                             [{'id': 1, 'name': 'Ada'}, {'id': 2, 'name': 'Jo'}, {'id': 3, 'name': 'Amir'}])
        with patch('app.jdbc.invoke_java', return_value={'rowCount': 2}) as bridge:
            jdbc_execute({'driver': 'sqlserver', 'url': 'jdbc:sqlserver://localhost'},
                         {**statement, 'batchUpdate': True, 'records': [{'name': 'Jo', 'id': '2'}, {'id': '3', 'name': 'Amir'}]})
            values = bridge.call_args.args[2]
        self.assertEqual((values['batch.0.parameter.0.value'], values['batch.0.parameter.1.value']), (2, 'Jo'))
        self.assertEqual((values['batch.1.parameter.0.value'], values['batch.1.parameter.1.value']), (3, 'Amir'))

    def context(self, resources=None, payload=None):
        value = payload or {}
        return {"input": value, "last": value, "vars": {}, "resources": resources or {}, "properties": {}, "logs": [], "context": {}, "activities": {}, "tasks": {}}

    def test_jdbc_query_update_dynamic_parameters_and_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            database = str(Path(folder) / "orders.db")
            connection = {"driver": "sqlite", "url": database}
            jdbc_execute(connection, {"operation": "dynamic", "sql": "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer TEXT, status TEXT)"})
            inserted = jdbc_execute(connection, {"operation": "insert", "sql": "INSERT INTO orders(customer,status) VALUES (:customer,:status)", "parameters": {"customer": "Ada", "status": "NEW"}})
            self.assertEqual(inserted["noOfUpdates"], 1)
            queried = jdbc_execute(connection, {"operation": "query", "sql": "SELECT id,customer,status FROM orders WHERE status=:status", "parameters": {"status": "NEW"}, "maxRows": 10})
            self.assertEqual(queried["resultSet"]["Record"][0]["customer"], "Ada")
            self.assertEqual([item["name"] for item in queried["columns"]], ["id", "customer", "status"])
            catalog = jdbc_metadata(connection)
            self.assertEqual(catalog["tables"][0]["name"], "orders")
            self.assertEqual(catalog["tables"][0]["columns"][0]["name"], "id")
            updated = jdbc_execute(connection, {"operation": "update", "sql": "UPDATE orders SET status=:status WHERE customer=:customer",
                "parameters": {"customer": "Ada", "status": "SHIPPED"}})
            self.assertEqual(updated["noOfUpdates"], 1)
            deleted = jdbc_execute(connection, {"operation": "delete", "sql": "DELETE FROM orders WHERE status=:status",
                "parameters": {"status": "SHIPPED"}})
            self.assertEqual(deleted["noOfUpdates"], 1)
            jdbc_execute(connection, {"operation": "insert", "sql": "INSERT INTO orders(customer,status) VALUES ('Jo','NEW')"})
            jdbc_execute(connection, {"operation": "truncate", "sql": "TRUNCATE TABLE orders"})
            self.assertEqual(jdbc_execute(connection, {"operation": "query", "sql": "SELECT * FROM orders"})["rows"], [])

    def test_jdbc_batch_binds_by_sql_name_instead_of_record_key_order(self):
        with tempfile.TemporaryDirectory() as folder:
            connection = {"driver": "sqlite", "url": str(Path(folder) / "batch.db")}
            jdbc_execute(connection, {"operation": "dynamic", "sql": "CREATE TABLE orders (id INTEGER, name TEXT, note TEXT)"})
            jdbc_execute(connection, {"operation": "insert", "sql": "INSERT INTO orders VALUES (:id,:name,:note)",
                "batchUpdate": True, "interpretEmptyStringAsNull": True,
                "records": [{"note": "", "name": "Ada", "id": 1}, {"name": "Jo", "id": 2, "note": "ready"}]})
            rows = jdbc_execute(connection, {"operation": "query", "sql": "SELECT * FROM orders ORDER BY id"})["rows"]
            self.assertEqual(rows, [{"id": 1, "name": "Ada", "note": None}, {"id": 2, "name": "Jo", "note": "ready"}])

    def test_jdbc_native_procedure_passes_typed_values_in_declared_order(self):
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.description = [("status",)]
        cursor.fetchall.return_value = [("OK",)]
        cursor.nextset.return_value = False
        cursor.callproc.return_value = [7, "shipped"]
        with patch("app.jdbc.connect", return_value=connection):
            result = jdbc_execute({"driver": "mysql"}, {"operation": "call", "procedure": "ship_order",
                "parameters": {"status": "shipped", "id": "7"},
                "preparedParameters": [{"name": "id", "type": "integer"}, {"name": "status", "type": "string"}]})
        cursor.callproc.assert_called_once_with("ship_order", [7, "shipped"])
        self.assertEqual(result["resultSets"], [[{"status": "OK"}]])

    def test_jdbc_binding_ignores_quoted_and_commented_markers(self):
        sql = """SELECT ':ignored ?', q'[it's :quoted]', $$:dollar ?$$, "a:b", value::text
                  FROM orders /* :comment ? */ WHERE id=:id OR parent=:id -- :also_ignored"""
        expected = sql.replace("id=:id", "id=%s").replace("parent=:id", "parent=%s")
        self.assertEqual(_normalize_sql(sql, {"id": 7}, "postgresql"), (expected, [7, 7]))
        self.assertEqual(_normalize_sql("SELECT '?' WHERE id=?", [7], "oracle"),
                         ("SELECT '?' WHERE id=:1", [7]))
        with self.assertRaisesRegex(JdbcAdapterError, "Missing SQL parameter: id"):
            _normalize_sql("SELECT 1 WHERE id=:id", {}, "postgresql")

    def test_jdbc_insert_fallback_subsets_and_returning_persist(self):
        with tempfile.TemporaryDirectory() as folder:
            connection = {"driver": "sqlite", "url": str(Path(folder) / "orders.db")}
            def run(operation, sql, **config):
                return jdbc_execute(connection, {"operation": operation, "sql": sql, **config})
            run("dynamic", "CREATE TABLE orders(id INTEGER PRIMARY KEY, label TEXT UNIQUE)")
            self.assertEqual(run("insert", "INSERT INTO orders VALUES (1,'one') RETURNING id")["rows"], [{"id": 1}])
            update = {"insertIfRecordDoesNotExist": True, "InsertStatement": "INSERT INTO orders VALUES (:id,:label)",
                      "batchUpdate": True}
            self.assertEqual(run("update", "UPDATE orders SET label=:label WHERE id=:id", **update,
                                 records=[{"label": "updated", "id": 1}, {"id": 2, "label": "new"}])["noOfUpdates"], 2)
            self.assertEqual(run("insert", "INSERT INTO orders VALUES (9,'wrong')", batchUpdate=True,
                                 records=[])["noOfUpdates"], 0)
            with self.assertRaises(JdbcAdapterError):
                run("update", "UPDATE orders SET label=:label WHERE id=:id", **update,
                    records=[{"id": 3, "label": "rollback"}, {"id": 4, "label": "new"}])
            query = {"processInSubsets": True, "subsetSize": 1}
            first = run("query", "SELECT * FROM orders ORDER BY id", **query)
            self.assertEqual((first["lastSubset"], first["nextRowOffset"]), (False, 1))
            last = run("query", "SELECT * FROM orders ORDER BY id", **query, rowOffset=first["nextRowOffset"])
            self.assertEqual((last["rows"], last["lastSubset"], last["nextRowOffset"]), ([{"id": 2, "label": "new"}], True, None))
            capped = run("query", "SELECT * FROM orders ORDER BY id", maxRows=1, processInSubsets=True, subsetSize=5)
            self.assertEqual((capped["rowCount"], capped["lastSubset"]), (1, True))

    def test_jdbc_prepared_parameter_metadata_coerces_runtime_input_types(self):
        values = _parameters({
            "preparedParameters": [
                {"name": "orderId", "type": "integer"},
                {"name": "active", "type": "boolean"},
                {"name": "amount", "type": "number"},
            ],
            "parameters": {"orderId": "42", "active": "true", "amount": "19.75"},
        })
        self.assertEqual(values, {"orderId": 42, "active": True, "amount": 19.75})
        sql, parameters = _normalize_sql("SELECT value::text FROM orders WHERE id=:orderId", values, "sqlserver")
        self.assertEqual(sql, "SELECT value::text FROM orders WHERE id=?")
        self.assertEqual(parameters, [42])

    def test_sqlserver_builds_odbc_string_from_jdbc_fields_and_uses_qmark_parameters(self):
        drivers = ["PostgreSQL Unicode(x64)", "ODBC Driver 18 for SQL Server"]
        connection_string = _sqlserver_connection_string({
            "url": "jdbc:sqlserver://db.example.test:1433;databaseName=orders;encrypt=true;trustServerCertificate=true",
            "username": "mina",
            "password": "p;ass}word",
        }, drivers)
        self.assertIn("DRIVER={ODBC Driver 18 for SQL Server}", connection_string)
        self.assertIn("SERVER={db.example.test,1433}", connection_string)
        self.assertIn("DATABASE={orders}", connection_string)
        self.assertIn("PWD={p;ass}}word}", connection_string)
        self.assertIn("Encrypt=yes", connection_string)
        self.assertIn("TrustServerCertificate=yes", connection_string)
        sql, parameters = _normalize_sql("SELECT * FROM orders WHERE id=:id AND status=:status", {"id": 7, "status": "NEW"}, "sqlserver")
        self.assertEqual(sql, "SELECT * FROM orders WHERE id=? AND status=?")
        self.assertEqual(parameters, [7, "NEW"])

    def test_sqlserver_and_oracle_default_to_pure_jdbc_without_native_clients(self):
        sqlserver = {"driver":"sqlserver", "host":"db01", "port":1433, "database":"orders", "encrypt":True, "trustServerCertificate":False}
        self.assertTrue(_uses_java(sqlserver))
        self.assertEqual(_java_driver_class(sqlserver), "com.microsoft.sqlserver.jdbc.SQLServerDriver")
        self.assertEqual(_java_jdbc_url(sqlserver), "jdbc:sqlserver://db01:1433;databaseName=orders;encrypt=true;trustServerCertificate=false")
        oracle = {"driver":"oracle", "host":"ora01", "port":1521, "serviceName":"ORCLPDB1"}
        self.assertTrue(_uses_java(oracle))
        self.assertEqual(_java_driver_class(oracle), "oracle.jdbc.OracleDriver")
        self.assertEqual(_java_jdbc_url(oracle), "jdbc:oracle:thin:@//ora01:1521/ORCLPDB1")

    def test_sqlserver_adds_driver_to_odbc_attributes_and_reports_missing_driver(self):
        value = _sqlserver_connection_string({"url": "Server=db01;Database=orders;Trusted_Connection=yes"}, ["ODBC Driver 17 for SQL Server"])
        self.assertTrue(value.startswith("DRIVER={ODBC Driver 17 for SQL Server};Server=db01"))
        with self.assertRaisesRegex(JdbcAdapterError, "Install Microsoft ODBC Driver 18"):
            _sqlserver_connection_string({"host": "db01"}, ["PostgreSQL Unicode(x64)"])

    def test_database_jdbc_urls_are_normalized_for_native_drivers(self):
        self.assertEqual(_connection_url({"url": "jdbc:postgresql://db01:5432/orders"}, "jdbc:"), "postgresql://db01:5432/orders")
        db2 = _db2_connection_string({"url": "jdbc:db2://db02:50001/inventory", "username": "mina", "password": "secret"})
        self.assertIn("DATABASE=inventory", db2)
        self.assertIn("HOSTNAME=db02", db2)
        self.assertIn("PORT=50001", db2)
        sql, values = _normalize_sql("SELECT * FROM item WHERE id=:id", {"id": 9}, "db2")
        self.assertEqual((sql, values), ("SELECT * FROM item WHERE id=?", [9]))
        oracle_sql, oracle_values = _normalize_sql("SELECT * FROM item WHERE id=:id", {"id": 9}, "oracle")
        self.assertEqual((oracle_sql, oracle_values), ("SELECT * FROM item WHERE id=:id", {"id": 9}))

    def test_databricks_jdbc_url_and_pat_settings(self):
        settings = _databricks_settings({
            "url": "jdbc:databricks://dbc-example.cloud.databricks.com:443/default;httpPath=/sql/1.0/warehouses/abc;AuthMech=3;Auth_AccessToken=token-value",
            "catalog": "main", "schema": "sales", "authentication": "Personal Access Token",
        })
        self.assertEqual(settings["server_hostname"], "dbc-example.cloud.databricks.com")
        self.assertEqual(settings["http_path"], "/sql/1.0/warehouses/abc")
        self.assertEqual(settings["access_token"], "token-value")
        self.assertEqual(settings["catalog"], "main")
        sql, values = _normalize_sql("SELECT * FROM orders WHERE state=:state", {"state": "OPEN"}, "databricks")
        self.assertEqual((sql, values), ("SELECT * FROM orders WHERE state=?", ["OPEN"]))

    def test_rabbit_send_checks_routing_and_only_sets_positive_expiration(self):
        connection = MagicMock()
        channel = connection.channel.return_value
        sdk = types.ModuleType('pika')
        sdk.BasicProperties = lambda **fields: fields
        sdk.exceptions = types.SimpleNamespace(UnroutableError=type('UnroutableError', (Exception,), {}),
                                              NackError=type('NackError', (Exception,), {}))
        config = {'brokerType': 'RabbitMQ'}
        with patch.dict(sys.modules, {'pika': sdk}), patch.object(amqp, '_rabbit_connection', return_value=connection):
            for ttl, expected in ((None, None), (0, None), (120, '120')):
                with self.subTest(ttl=ttl):
                    self.assertTrue(amqp.send(config, {'queueName': 'queue', 'body': 'message', 'expiration': ttl})['sendResult'])
                    self.assertTrue(channel.basic_publish.call_args.kwargs['mandatory'])
                    self.assertEqual(channel.basic_publish.call_args.kwargs['properties']['expiration'], expected)
            self.assertEqual(channel.confirm_delivery.call_count, 3)
            channel.basic_publish.side_effect = sdk.exceptions.UnroutableError()
            with self.assertRaisesRegex(amqp.AmqpAdapterError, 'could not be routed'):
                amqp.send(config, {'exchangeName': 'exchange', 'destinationType': 'Exchange'})
        self.assertEqual(connection.close.call_count, 4)

    def test_rabbit_manual_get_uses_workflow_managed_delivery(self):
        config = {'brokerType': 'RabbitMQ'}
        activity = {'operation': 'get', 'acknowledgeMode': 'Client'}
        with patch.object(amqp, '_rabbit_receive', return_value=('message', 'settlement')) as receive:
            self.assertEqual(amqp.get(config, activity), ('message', 'settlement'))
        receive.assert_called_once_with(config, activity, True)

    def test_amqp_memory_send_receive_confirm_and_dead_letter(self):
        runtime = WorkflowRuntime()
        resource = SharedResource(id="amqp", type="amqp", name="AMQP", config={"mode": "memory", "brokerType": "RabbitMQ"})
        resources = {resource.id: resource}
        send = Activity(id="send", type="amqp", name="Send", config={"operation": "send", "resourceId": "amqp", "queueName": "orders", "body": "hello"})
        received = Activity(id="get", type="amqp", name="Get", config={"operation": "get", "resourceId": "amqp", "queueName": "orders", "acknowledgeMode": "Client"})
        asyncio.run(runtime.execute(send, self.context(resources)))
        message = asyncio.run(runtime.execute(received, self.context(resources)))
        self.assertEqual(message["body"], "hello")
        self.assertTrue(message["settlementToken"].startswith("amqp:"))
        self.assertTrue(asyncio.run(runtime.confirm_messages(message["settlementToken"]))["confirmed"])
        asyncio.run(runtime.execute(send, self.context(resources)))
        message = asyncio.run(runtime.execute(received, self.context(resources)))
        dead = Activity(id="dead", type="amqp", name="Dead", config={"operation": "dead_letter", "resourceId": "amqp", "settlementToken": message["settlementToken"], "deadLetterReason": "invalid"})
        from app.faults import MinaFault
        other = SharedResource(id="other", type="amqp", name="Other", config={"mode": "memory"})
        resources[other.id] = other
        dead.config["resourceId"] = other.id
        with self.assertRaisesRegex(MinaFault, "AMQP connection"):
            asyncio.run(runtime.execute(dead, self.context(resources)))
        self.assertIn(message["settlementToken"], runtime.acknowledgements)
        dead.config["resourceId"] = resource.id
        unrelated = runtime.register_acknowledgement("jms", "other")
        dead.config["settlementToken"] = unrelated
        with self.assertRaisesRegex(MinaFault, "AMQP connection"):
            asyncio.run(runtime.execute(dead, self.context(resources)))
        self.assertIn(unrelated, runtime.acknowledgements)
        dead.config["settlementToken"] = message["settlementToken"]
        result = asyncio.run(runtime.execute(dead, self.context(resources)))
        self.assertEqual(result["status"], "Success")
        self.assertEqual(len(runtime.messages["amqp:amqp:orders:$deadletter"]), 1)

    def test_external_command_captures_and_splits_output(self):
        runtime = WorkflowRuntime()
        command = f'{sys.executable} -c "print(123);print(456)"'
        activity = Activity(id="command", type="basic", name="Command", config={"operation": "external_command", "command": command, "provideCommandOutput": True, "outputLineSplitting": "AtOperatingSystemLineEnd"})
        result = asyncio.run(runtime.execute(activity, self.context()))
        self.assertEqual(result["returnCode"], 0)
        self.assertEqual(result["output"], ["123", "456"])

    @unittest.skipUnless(__import__("importlib").util.find_spec("openpyxl"), "openpyxl is installed by backend requirements")
    def test_excel_reads_all_tabs_and_builds_nested_json(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "orders.xlsx"; workbook = Workbook(); first = workbook.active; first.title = "Orders"
            first.append(["id", "customer.name", "customer.city"]); first.append([1, "Ada", "London"])
            second = workbook.create_sheet("Summary"); second.append(["count"]); second.append([1]); workbook.save(path); workbook.close()
            result = WorkflowRuntime.read_excel({"filePath": str(path), "headerRow": 1, "startRow": 2, "nestedHeaders": True})
            self.assertEqual(result["workbook"]["sheetCount"], 2)
            self.assertEqual(result["workbook"]["sheets"][0]["rows"][0]["customer"]["name"], "Ada")


if __name__ == "__main__":
    unittest.main()
