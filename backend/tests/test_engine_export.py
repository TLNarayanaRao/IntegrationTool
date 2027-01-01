"""Exercise selective engine exports in an isolated Python process."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / 'app' / 'raw_python.py'
SPEC = importlib.util.spec_from_file_location('engine_export_compiler', SOURCE)
compiler = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.raw_python import engine_python_files
SPEC.loader.exec_module(compiler)


class EngineExportTests(unittest.TestCase):
    BASE = {'runtime', 'models', 'transform_compat', 'mapper', 'mapping_literals', 'time_utils', 'flow_graph', 'flow_intake', 'group_execution', 'data_formats',
            'faults', 'input_report', 'json_exact', 'schema_validation', 'retry_policy', 'mapper_binding', 'mapper_coercions', 'mapper_xml', 'xml_names', 'xsd_catalog', 'mapping_documents', 'mapping_shapes', 'mapper_document_xslt', 'mapper_library', 'observability',
            'variable_state', 'task_variable_schema', 'schema_import', 'runtime_lookups', 'tracked_fields', 'text_safety', 'project_files'}

    def project(self, kind='log'):
        return dict(id='sample', name='Sample', resources=[], tasks=[dict(
            id='main', name='Main', kind='starter', groups=[],
            activities=[dict(id='a', type=kind, name='Activity', config={})], transitions=[])])

    def modules(self, project):
        return {Path(name).stem for name in compiler.engine_python_files(project, {'local': []})
                if name.startswith('application/engine/') and not name.endswith('__init__.py')}

    def test_named_routes_preserve_task_semantics_and_isolate_configs(self):
        project = self.project('start')
        task = project['tasks'][0]
        task['activities'] += [
            dict(id='b', type='mapper', name='Map Order', config={
                'mappings': [{'target': 'total', 'source': '${input.total}'}],
                'lookup': {'K': 'letter', 'K': 'kelvin', '__debug__': 'special'}}),
            dict(id='c', type='log', name='Map-Order', config={}),
            dict(id='d', type='log', name='Map Order 2', config={}),
            dict(id='e', type='end', name='End\nraise Exception()', config={})]
        task['groups'] = [
            dict(id='in', name='Rows', type='iterate', member_activity_ids=['b'],
                 parent_group_id='out', config={'collection': '${input.rows}'}),
            dict(id='out', name='Rows', type='scope', member_activity_ids=[])]
        task['transitions'] = [
            dict(id='ab', source='a', target='b'),
            dict(id='bc', source='b', target='c', type='success_condition',
                 condition='${last.total} > 0', label='Positive', color='#123456', bw_xpath={'v': 1}),
            dict(id='be', source='b', target='e', type='success_no_match'),
            dict(id='bd', source='b', target='d', type='error'),
            dict(id='ce', source='c', target='e'), dict(id='de', source='d', target='e')]
        files = compiler.engine_python_files(project, {'local': []})
        source = files['application/tasks/task_0_main.py'].decode()
        self.assertRegex(source, r'when\(\s*step_map_order,\s*step_map_order_2,')
        for snippet in ('otherwise(step_map_order,',
                        'on_error(step_map_order, step_map_order_2_2', 'parent_group_id=id_group_rows_2',
                        'def make_step_map_order()', "target='total'"):
            self.assertIn(snippet, source)
        with tempfile.TemporaryDirectory() as directory:
            for name, data in files.items():
                target = Path(directory, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            script = """
import json, sys
from application.engine.models import TaskDefinition
from application.project import build_project
expected = TaskDefinition.model_validate(json.load(sys.stdin))
actual = build_project().tasks[0]
assert actual == expected, actual
actual.activities[1].config['mappings'][0]['target'] = 'changed'
assert build_project().tasks[0] == expected
"""
            result = subprocess.run([sys.executable, '-E', '-c', script], cwd=directory,
                                    input=json.dumps(task), capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_imported_task_run_preserves_falsey_payload_and_packaged_context(self):
        project = self.project('start')
        task = project['tasks'][0]
        task['activities'] += [
            dict(id='call',name='Call',type='call_task',config={'taskId':'child','inputMappings':{'payload':'${input}'}}),
            dict(id='end',name='End',type='end',config={})]
        task['transitions'] = [dict(id='ac',source='a',target='call'),dict(id='ce',source='call',target='end')]
        project['tasks'].append(dict(id='child',name='Child',kind='subtask',groups=[],
            activities=[dict(id='s',name='Start',type='start',config={}),
                        dict(id='e',name='End',type='end',config={'inputMappings':{'value':'${input}','site':'${properties.site}'}})],
            transitions=[dict(id='se',source='s',target='e')]))
        files = compiler.engine_python_files(project, {'qa':[dict(key='site',value='test',data_type='string')]})
        self.assertIn(b'# Calls task_1_child.py', files['application/tasks/task_0_main.py'])
        self.assertIn(b'build_task_child()', files['application/project.py'])
        with tempfile.TemporaryDirectory() as directory:
            for name, data in files.items():
                target = Path(directory, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            script = """
import asyncio, os
os.environ['MINA_ENVIRONMENT'] = 'qa'
from application.tasks.task_0_main import run
from application.engine.runtime import WorkflowRuntime
WorkflowRuntime().close_application_senders('sample')
async def check():
    for payload in (False, 0, '', []):
        result = await run(payload)
        assert result.status == 'completed', result.logs
        assert result.output == {'value':payload,'site':'test'}, result.output
        assert type(result.output['value']) is type(payload)
    assert (await run(0,properties={'site':'override'})).output['site']=='override'
asyncio.run(check())
"""
            result = subprocess.run([sys.executable,'-E','-c',script],cwd=directory,capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_unused_resources_do_not_pull_in_connectors(self):
        project = self.project()
        project['resources'] = [dict(id='sap', type='sap', name='Unused SAP', config={})]
        self.assertEqual(self.modules(project), self.BASE)

    def test_http_policy_is_linked_for_write_preconditions(self):
        project = self.project('http')
        project['tasks'][0]['activities'][0]['config'] = {'operation': 'write_precondition'}
        self.assertTrue({'http_transport', 'http_policy'} <= self.modules(project))

    def test_mapping_sample_text_is_excluded_from_both_python_exports(self):
        project = self.project('mapper')
        marker = 'designer-only-map-sample'
        project['tasks'][0]['activities'][0]['config'] = {'sampleInputText': f'{{"id":"{marker}"}}'}
        build = compiler.engine_python_files
        with self.subTest(build=build.__name__):
            files = build(project, {'local': []})
            self.assertFalse(any(marker.encode() in content for content in files.values()))

    def test_connector_dependency_closure(self):
        base = self.BASE
        for kind, extra in [
            ('sap', {'sap', 'java_bridge'}), ('jdbc', {'jdbc', 'jdbc_pool', 'java_bridge', 'snowflake', 'sql_bindings'}),
            ('ems', {'java_bridge'}), ('jms', {'java_bridge'}),
            ('pubsub', {'google_pubsub'}), ('amqp', {'amqp'}),
            ('snowflake', {'snowflake', 'sql_bindings'}),
            ('script_transform', {'script_transform', 'transform_libraries', 'transform_engine',
                                  'transform_stream', 'file_batches', 'xsd_openapi'}),
            ('kafka', {'kafka_payload', 'kafka_client'}),
            ('file', {'file_operations'}), ('ftp', {'transfer','sftp','file_operations'}), ('sftp', {'transfer','sftp','file_operations'}),
            ('excel', {'excel_activity'}),
        ]:
            with self.subTest(kind=kind):
                self.assertEqual(self.modules(self.project(kind)), base | extra)

    def test_sap_over_kafka_includes_kafka_payload_codec(self):
        project = self.project('sap')
        project['tasks'][0]['activities'][0]['config'] = {'operation': 'idoc_listener', 'messagingSource': 'Kafka'}
        self.assertTrue({'kafka_payload', 'kafka_client'} <= self.modules(project))

    def test_format_activities_link_the_xsd_projection(self):
        for kind in ('xml', 'json', 'flat'):
            with self.subTest(kind=kind):
                self.assertEqual(self.modules(self.project(kind)), self.BASE | {'xsd_openapi'} | ({'data_stream','data_groups'} if kind=='flat' else set()))

    def test_subtasks_and_nested_transaction_groups_are_included(self):
        project = self.project()
        child = self.project('pubsub')['tasks'][0]
        child.update(id='child', kind='subtask', groups=[
            dict(id='outer', type='scope', name='Outer', member_activity_ids=['tx'], config={}), dict(
            id='tx', type='transaction_jdbc', name='Transaction', member_activity_ids=['a'],
            parent_group_id='outer', config={})])
        project['tasks'].append(child)
        self.assertTrue({'jdbc', 'java_bridge', 'google_pubsub'} <= self.modules(project))
        child['groups'].pop(0)
        with self.assertRaisesRegex(ValueError, 'invalid loop parent'):
            self.modules(project)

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
