"""Exercise selective engine exports in an isolated Python process."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / 'app' / 'raw_python.py'
SPEC = importlib.util.spec_from_file_location('engine_export_compiler', SOURCE)
compiler = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compiler)


class EngineExportTests(unittest.TestCase):
    BASE = {'runtime', 'models', 'transform_compat', 'mapper', 'mapping_literals', 'time_utils', 'flow_graph', 'flow_intake', 'group_execution', 'data_formats',
            'faults', 'schema_validation', 'retry_policy', 'mapper_binding', 'mapper_coercions', 'mapper_xml', 'xml_names', 'xsd_catalog', 'mapping_documents', 'mapper_document_xslt', 'observability',
            'variable_state', 'task_variable_schema', 'schema_import'}

    def project(self, kind='log'):
        return dict(id='sample', name='Sample', resources=[], tasks=[dict(
            id='main', name='Main', kind='starter', groups=[],
            activities=[dict(id='a', type=kind, name='Activity', config={})], transitions=[])])

    def modules(self, project):
        return {Path(name).stem for name in compiler.engine_python_files(project, {'local': []})
                if name.startswith('application/engine/') and not name.endswith('__init__.py')}

    def test_unused_resources_do_not_pull_in_connectors(self):
        project = self.project()
        project['resources'] = [dict(id='sap', type='sap', name='Unused SAP', config={})]
        self.assertEqual(self.modules(project), self.BASE)

    def test_mapping_sample_text_is_excluded_from_both_python_exports(self):
        project = self.project('mapper')
        marker = 'designer-only-map-sample'
        project['tasks'][0]['activities'][0]['config'] = {'sampleInputText': f'{{"id":"{marker}"}}'}
        for build in (compiler.engine_python_files, compiler.raw_python_files):
            with self.subTest(build=build.__name__):
                files = build(project, {'local': []})
                self.assertFalse(any(marker.encode() in content for content in files.values()))

    def test_connector_dependency_closure(self):
        base = self.BASE
        for kind, extra in [
            ('sap', {'sap', 'java_bridge'}), ('jdbc', {'jdbc', 'java_bridge', 'snowflake', 'sql_bindings'}),
            ('ems', {'java_bridge'}), ('jms', {'java_bridge'}),
            ('pubsub', {'google_pubsub'}), ('amqp', {'amqp'}),
            ('snowflake', {'snowflake', 'sql_bindings'}),
            ('script_transform', {'script_transform', 'transform_libraries', 'transform_engine',
                                  'transform_stream', 'file_batches', 'xsd_openapi'}),
            ('kafka', {'kafka_payload'}),
            ('file', {'file_operations'}), ('ftp', {'transfer','sftp','file_operations'}), ('sftp', {'transfer','sftp','file_operations'}),
            ('excel', {'excel_activity'}),
        ]:
            with self.subTest(kind=kind):
                self.assertEqual(self.modules(self.project(kind)), base | extra)

    def test_sap_over_kafka_includes_kafka_payload_codec(self):
        project = self.project('sap')
        project['tasks'][0]['activities'][0]['config'] = {'operation': 'idoc_listener', 'messagingSource': 'Kafka'}
        self.assertIn('kafka_payload', self.modules(project))

    def test_format_activities_link_the_xsd_projection(self):
        for kind in ('xml', 'json', 'flat'):
            with self.subTest(kind=kind):
                self.assertEqual(self.modules(self.project(kind)), self.BASE | {'xsd_openapi'} | ({'data_stream','data_groups'} if kind=='flat' else set()))

    def test_subtasks_and_nested_transaction_groups_are_included(self):
        project = self.project()
        child = self.project('pubsub')['tasks'][0]
        child.update(id='child', kind='subtask', groups=[dict(
            id='tx', type='transaction_jdbc', name='Transaction', member_activity_ids=['a'],
            parent_group_id='outer', config={})])
        project['tasks'].append(child)
        self.assertTrue({'jdbc', 'java_bridge', 'google_pubsub'} <= self.modules(project))

    def test_reduced_package_imports_and_executes_without_optional_modules(self):
        project = self.project('start')
        files = compiler.engine_python_files(project, {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, '-c',
                'import asyncio, sys; from application.main import run_task; '
                'asyncio.run(run_task("main", {"value": 42})); '
                'assert not any("application.engine." + m in sys.modules for m in '
                '["sap", "jdbc", "amqp", "snowflake", "java_bridge", "google_pubsub", "script_transform"])'],
                cwd=directory, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_cli_reports_activity_failure_instead_of_final_job_summary(self):
        project = self.project('throw')
        project['tasks'][0]['activities'][0]['config'] = {'message': 'Expected archive activity failure'}
        files = compiler.engine_python_files(project, {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, 'run.py', '--task', 'main'],
                                    cwd=directory, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('RuntimeError: Task Main failed: Expected archive activity failure', result.stderr)

    def test_selected_adapter_executes_after_lazy_import(self):
        project = self.project('jdbc')
        project['resources'] = [dict(id='db', type='jdbc', name='SQLite', config={'driver': 'sqlite', 'database': ':memory:'})]
        project['tasks'][0]['activities'][0]['config'] = dict(resourceId='db', operation='query', sql='SELECT 42 AS answer')
        files = compiler.engine_python_files(project, {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, '-c',
                'import asyncio; from application.main import run_task; '
                'asyncio.run(run_task("main"))'], cwd=directory,
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_exported_idoc_parser_serializes_one_document(self):
        files = compiler.engine_python_files(self.project('sap'), {'local': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, body in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, '-c',
                'import copy, json; from application.engine.sap import SapAdapter; '
                'value = SapAdapter().execute("idoc_parser", '
                '{"idocType":"ARTMAS05", "idocOutputMode":"JSON"}, '
                '"<ARTMAS05><IDOC><EDI_DC40><DOCNUM>123456789</DOCNUM></EDI_DC40></IDOC></ARTMAS05>"); '
                'assert json.dumps(copy.deepcopy(value)).count("123456789") == 1; '
                'assert value["SAPIDoc"]["IDOC"] == value["SAPIDoc"]["ARTMAS05"]["IDOC"]; '
                'from application.engine.runtime import WorkflowRuntime; '
                'from application.engine.models import Activity; '
                'runtime = WorkflowRuntime(); '
                'ctx = {"last":{"destination":"EMS_QUEUE", "published":True}, "input":{}, '
                '"properties":{}, "vars":{}, "context":{}}; '
                'runtime.record_activity_output(Activity(id="Parser", name="Parser", type="sap"), value, ctx); '
                'activity = Activity(id="send", name="Kafka", type="kafka", config={"message":"${last}", '
                '"inputMappings":{"message":"${Parser.SAPIDoc.ARTMAS05}"}}); '
                'assert runtime.resolve_activity_config(activity, ctx)["message"] == value["SAPIDoc"]["ARTMAS05"]'],
                cwd=directory, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
