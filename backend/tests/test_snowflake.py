import asyncio
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.models import Activity, SharedResource
from app.runtime import WorkflowRuntime
from app.snowflake import SnowflakeAdapterError, entity_metadata, execute, list_entities


class SnowflakeConnectorTests(unittest.TestCase):
    def test_bulk_copy_and_purge_only_target_this_upload(self):
        stages = set()
        for _ in range(2):
            connection = Mock()
            cursor = connection.cursor.return_value
            cursor.description = None
            with patch('app.snowflake.connect', return_value=connection):
                execute({}, {'operation': 'bulk_load', 'tableName': 'ORDERS',
                             'purgeStageFiles': True}, [{'ID': 1}])
            upload, copy, remove = [call.args[0] for call in cursor.execute.call_args_list]
            stage = upload.split(' AUTO_COMPRESS')[0].split()[-1]
            self.assertRegex(stage, r'^@~/mina_[a-f0-9]{32}/$')
            self.assertIn(f' FROM {stage} FILE_FORMAT=', copy)
            self.assertIn('PURGE=TRUE', copy)
            self.assertEqual(remove, f'REMOVE {stage}')
            stages.add(stage)
        self.assertEqual(len(stages), 2)

    def test_bulk_load_checks_put_result_and_uses_qualified_table_stage(self):
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.description = [('status',), ('target',)]
        config = {'operation': 'bulk_load', 'stageType': 'TableStage', 'tableName': 'ORDERS'}
        resource = {'database': 'QA', 'schema': 'PUBLIC'}
        with patch('app.snowflake.connect', return_value=connection):
            cursor.fetchall.return_value = [('ERROR', 'failed.csv')]
            with self.assertRaisesRegex(SnowflakeAdapterError, 'did not upload'):
                execute(resource, config, [{'ID': 1}])
            # The failed PUT is followed only by removal of this load's stage folder.
            self.assertEqual(cursor.execute.call_count, 2)
            self.assertTrue(cursor.execute.call_args.args[0].startswith('REMOVE @"QA"."PUBLIC".%"ORDERS"/mina_'))
            cursor.fetchall.side_effect = [[('UPLOADED', 'orders.csv.gz')], [('LOADED', 'orders.csv.gz')]]
            execute(resource, config, [{'ID': 2}])
            sql = cursor.execute.call_args_list[-2].args[0]
            self.assertIn(' FROM @"QA"."PUBLIC".%"ORDERS"/mina_', sql)
            self.assertIn(" FILES=('orders.csv.gz')", sql)

    def test_strict_insert_rolls_back_on_a_later_batch_failure(self):
        from unittest.mock import call
        resource = {'database': 'SALES', 'schema': 'PUBLIC'}
        config = {'operation': 'insert', 'entity': 'ORDERS', 'batchSize': 1, 'faultOnBatchFailure': True}
        rows = [{'ORDER_ID': 1}, {'ORDER_ID': 2}]
        for fail in (False, True):
            with self.subTest(fail=fail):
                connection = Mock()
                cursor = connection.cursor.return_value
                cursor.rowcount = 1
                if fail:
                    cursor.executemany.side_effect = [None, RuntimeError('second batch rejected')]
                with patch('app.snowflake.connect', return_value=connection):
                    if fail:
                        with self.assertRaisesRegex(SnowflakeAdapterError, 'second batch rejected'):
                            execute(resource, config, rows)
                        connection.commit.assert_not_called()
                        connection.rollback.assert_called_once_with()
                    else:
                        self.assertEqual(execute(resource, config, rows)['rowsAffected'], 2)
                        connection.rollback.assert_not_called()
                        connection.commit.assert_called_once_with()
                connection.autocommit.assert_called_once_with(False)
                self.assertLess(connection.mock_calls.index(call.autocommit(False)),
                                next(i for i, item in enumerate(connection.mock_calls) if item[0]=='cursor().executemany'))
                cursor.close.assert_called_once()
                connection.close.assert_called_once()

    def test_error_codes_use_mina_product_identity(self):
        error = SnowflakeAdapterError("Test error")
        self.assertEqual(error.code, "MINA-SNOWFLAKE_DATABASE_JDBC-500009")

    def setUp(self):
        self.resource = SharedResource(
            id="snowflake-main", type="snowflake", name="Snowflake JDBC",
            config={
                "mode": "mock", "account": "demo.us-west-2.aws", "warehouse": "COMPUTE_WH",
                "database": "SALES", "schema": "PUBLIC",
                "mockEntities": [{
                    "database": "SALES", "schema": "PUBLIC", "name": "ORDERS", "entityType": "BASE TABLE",
                    "columns": [
                        {"name": "ORDER_ID", "dataType": "NUMBER", "xsdType": "integer", "notNull": True, "primaryKey": True},
                        {"name": "CUSTOMER", "dataType": "VARCHAR", "xsdType": "string", "notNull": False, "primaryKey": False},
                    ],
                }],
            },
        )

    def runtime(self, operation, config, payload):
        activity = Activity(id="sf", type="snowflake", name=f"Snowflake {operation}", config={"operation": operation, "resourceId": self.resource.id, **config})
        context = {"input": payload, "last": payload, "vars": {}, "resources": {self.resource.id: self.resource}, "properties": {}, "logs": [], "context": {}}
        return asyncio.run(WorkflowRuntime().execute(activity, context))

    def test_mock_insert_query_update_delete_and_bulk_load_contracts(self):
        inserted = self.runtime("insert", {"batchSize": 100}, [{"ORDER_ID": 1}, {"ORDER_ID": 2}])
        self.assertEqual(inserted, {"rowsAttempted": 2, "rowsAffected": 2, "batchFailures": []})
        queried = self.runtime("query", {"maximumRows": 1, "mockRows": [{"ORDER_ID": 1}, {"ORDER_ID": 2}]}, {})
        self.assertEqual(queried, {"rows": [{"ORDER_ID": 1}], "rowCount": 1})
        self.assertEqual(self.runtime("update", {"mockRowsAffected": 3}, {"ORDER_ID": 1})["rowsAffected"], 3)
        self.assertEqual(self.runtime("delete", {"mockRowsAffected": 1}, {"ORDER_ID": 1})["rowsAffected"], 1)
        bulk = self.runtime("bulk_load", {"filePath": "orders.csv"}, [{"ORDER_ID": 1}])
        self.assertEqual(bulk["loadResults"][0]["STATUS"], "LOADED")
        self.assertEqual(bulk["loadResults"][0]["ROWS_LOADED"], 1)

    def test_metadata_retrieval_stores_table_view_columns_and_xsd_types(self):
        entities = list_entities(self.resource.config, pattern="ORDER")
        self.assertEqual(entities[0]["name"], "ORDERS")
        metadata = entity_metadata(self.resource.config, "SALES", "PUBLIC", "ORDERS")
        self.assertEqual(metadata["columns"][0]["xsdType"], "integer")
        self.assertTrue(metadata["columns"][0]["primaryKey"])
        with self.assertRaises(SnowflakeAdapterError):
            entity_metadata(self.resource.config, "SALES", "PUBLIC", "MISSING")

    def test_zero_maximum_rows_fetches_every_row_in_mock_and_driver_modes(self):
        mock_rows = [{"ORDER_ID": index} for index in range(120)]
        self.assertEqual(self.runtime("query", {"maximumRows": 0, "mockRows": mock_rows}, {})["rows"], mock_rows)
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.description = [("ORDER_ID",)]
        cursor.fetchall.return_value = [(index,) for index in range(120)]
        with patch("app.snowflake.connect", return_value=connection):
            result = execute({}, {"operation": "query", "statement": "SELECT ORDER_ID FROM ORDERS", "maximumRows": 0}, {})
        self.assertEqual(result["rows"], mock_rows)
        cursor.fetchmany.assert_not_called()

    def test_connection_and_entity_endpoints_support_design_time_mock(self):
        client = TestClient(app)
        connection = client.post("/api/connections/test", json=self.resource.model_dump())
        self.assertEqual(connection.status_code, 200)
        self.assertTrue(connection.json()["ok"])
        discovered = client.post("/api/snowflake/entities", json={"resource": self.resource.model_dump(), "pattern": "ORDER"})
        self.assertEqual(discovered.status_code, 200)
        self.assertEqual(discovered.json()["entities"][0]["entityType"], "BASE TABLE")
        downloaded = client.post("/api/snowflake/entities", json={"resource": self.resource.model_dump(), "database": "SALES", "schema": "PUBLIC", "entity": "ORDERS"})
        self.assertEqual(downloaded.json()["entity"]["columns"][1]["xsdType"], "string")

    def test_insert_merge_requires_documented_batch_size_and_match_columns(self):
        # Mock mode exposes deterministic results; external validation is asserted through the builder contract.
        class Connection:
            def cursor(self): return self
            def close(self): pass
            def commit(self): pass
            def execute(self, *args, **kwargs): self.rowcount = 0; return self
            def executemany(self, *args, **kwargs): self.rowcount = 0; return self

        from unittest.mock import patch
        with patch("app.snowflake.connect", return_value=Connection()):
            with self.assertRaises(SnowflakeAdapterError):
                execute({"database": "SALES", "schema": "PUBLIC"}, {"operation": "insert", "entity": "ORDERS", "merge": True, "batchSize": 100, "mergeOnColumns": "ORDER_ID"}, [{"ORDER_ID": 1}])

    def test_update_and_delete_without_where_columns_are_refused_unless_opted_in(self):
        resource = {"database": "SALES", "schema": "PUBLIC"}
        for operation in ("update", "delete"):
            connection = Mock()
            cursor = connection.cursor.return_value
            cursor.rowcount = 3
            with patch("app.snowflake.connect", return_value=connection):
                with self.assertRaisesRegex(SnowflakeAdapterError, "Parameter Columns"):
                    execute(resource, {"operation": operation, "entity": "ORDERS"}, [{"STATUS": "X"}])
                cursor.execute.assert_not_called()
                connection.close.assert_called_once()
                result = execute(resource, {"operation": operation, "entity": "ORDERS", "allowAllRows": True}, [{"STATUS": "X"}])
            self.assertEqual(result["rowsAffected"], 3)
            self.assertNotIn("WHERE", cursor.execute.call_args.args[0])
            connection = Mock()
            connection.cursor.return_value.rowcount = 1
            with patch("app.snowflake.connect", return_value=connection):
                execute(resource, {"operation": operation, "entity": "ORDERS", "parameterColumns": "ID"}, [{"ID": 1, "STATUS": "X"}])
            self.assertIn('WHERE "ID"=%s', connection.cursor.return_value.execute.call_args.args[0])

    def test_bulk_load_keeps_stage_folder_only_when_configured(self):
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.description = None
        with patch("app.snowflake.connect", return_value=connection):
            execute({}, {"operation": "bulk_load", "tableName": "ORDERS", "keepStageFiles": True}, [{"ID": 1}])
        self.assertFalse(any(c.args[0].startswith("REMOVE") for c in cursor.execute.call_args_list))
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.description = None
        cursor.execute.side_effect = lambda sql, *a: (_ for _ in ()).throw(RuntimeError("copy failed")) if sql.startswith("COPY") else None
        with patch("app.snowflake.connect", return_value=connection):
            with self.assertRaisesRegex(SnowflakeAdapterError, "copy failed"):
                execute({}, {"operation": "bulk_load", "tableName": "ORDERS"}, [{"ID": 1}])
        self.assertTrue(cursor.execute.call_args.args[0].startswith("REMOVE @~/mina_"))

    def test_bulk_load_validates_on_error_file_format_and_named_stage(self):
        def run(**extra):
            connection = Mock()
            cursor = connection.cursor.return_value
            cursor.description = None
            with patch("app.snowflake.connect", return_value=connection):
                execute({}, {"operation": "bulk_load", "tableName": "ORDERS", "stageType": "NamedStage", **extra}, [{"ID": 1}])
            return [c.args[0] for c in cursor.execute.call_args_list]

        sql = run(namedStage="my_stage", onError="SKIP_FILE_<num>%", skipFileErrorPercentage=5, fileFormat="JSON")
        self.assertTrue(sql[0].split(" AUTO_COMPRESS")[0].split()[-1].startswith("@my_stage/mina_"))
        self.assertIn("ON_ERROR='SKIP_FILE_5.0%'", sql[1])
        self.assertIn("FILE_FORMAT=(TYPE=JSON)", sql[1])
        self.assertIn('@"odd stage""x"/mina_', run(namedStage='odd stage"x')[0])
        for bad in ({"onError": "CONTINUE' PURGE=TRUE --"}, {"fileFormat": "CSV) PURGE=TRUE --"},
                    {"namedStage": "s/x' --"}, {"namedStage": ""}):
            with self.assertRaises(SnowflakeAdapterError):
                run(**({"namedStage": "s"} | bad))


if __name__ == "__main__":
    unittest.main()
