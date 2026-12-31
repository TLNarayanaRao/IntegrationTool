"""Standalone compiler tests that do not need the Studio API dependencies."""
import asyncio
import importlib.util
import json
import os
import shlex
import sqlite3
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[1] / 'app' / 'raw_python.py'
spec = importlib.util.spec_from_file_location('raw_python_compiler', MODULE)
compiler = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.raw_python import engine_python_files
spec.loader.exec_module(compiler)


class RawPythonTests(unittest.TestCase):
    def test_exported_sap_ignores_inactive_snc_mappings(self):
        project = self.project()
        project['resources'] = [{'id': 'sap', 'type': 'sap', 'name': 'SAP', 'config': {}}]
        project['tasks'] = [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [],
            'activities': [{'id': 'sap', 'type': 'sap', 'name': 'SAP', 'config': {'operation': 'idoc_listener', 'resourceId': 'sap'}}], 'transitions': []}]
        files = engine_python_files(project, {'qa': []})
        # Load the generated helper in its package so relative imports resolve.
        import types
        package = types.ModuleType('sap_export_regression')
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {package.__name__: package}):
            package.__path__ = [str(Path(directory) / 'application')]
            for name, contents in files.items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(contents)
            runtime = importlib.import_module(f'{package.__name__}.engine.runtime').WorkflowRuntime()
            ctx = {'properties': {'connections.sap.host':'example.invalid','sap.type':'dedicated'}}
            raw = {'connectionType':'${properties.sap.type}', 'applicationServerHost':'${properties.connections.sap.host}',
                   'sncPartnerName':'${properties.connections.sap.partner}'}
            resolved = runtime.resolve_sap_connection(raw, ctx)
            self.assertEqual(resolved['applicationServerHost'], 'example.invalid')
            self.assertNotIn('sncPartnerName', resolved)
            self.assertIn('sncPartnerName', raw)
            ctx['properties'].update({'sap.type':'snc','connections.sap.partner':'partner'})
            self.assertEqual(runtime.resolve_sap_connection(raw, ctx)['sncPartnerName'], 'partner')

    def project(self):
        return {
            'id': 'example', 'name': 'Example', 'schemas': [],
            'resources': [{'id': 'k1', 'type': 'kafka', 'name': 'Memory Kafka', 'config': {'mode': 'memory', 'bootstrapServers': '${properties.kafka.servers}'}}],
            'tasks': [
                {'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [], 'activities': [
                    {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                    {'id': 'c', 'type': 'call_task', 'name': 'Call', 'config': {'taskId': 'child', 'inputMappings': {'value': '${input.value}'}}},
                    {'id': 'p', 'type': 'kafka', 'name': 'Publish', 'config': {'operation': 'publish', 'resourceId': 'k1', 'topic': 'orders', 'message': '${last}'}},
                    {'id': 'r', 'type': 'kafka', 'name': 'Receive', 'config': {'operation': 'receive', 'resourceId': 'k1', 'topic': 'orders'}},
                    {'id': 'e', 'type': 'end', 'name': 'End', 'config': {}}],
                 'transitions': [{'source': a, 'target': b} for a, b in zip('scpr', 'cpre')]},
                {'id': 'child', 'name': 'Child', 'kind': 'subtask', 'groups': [], 'activities': [
                    {'id': 'cs', 'type': 'start', 'name': 'Start', 'config': {}},
                    {'id': 'ce', 'type': 'end', 'name': 'End', 'config': {'inputMappings': {'result.answer.value': '${input.value}'}}}],
                 'transitions': [{'source': 'cs', 'target': 'ce'}]},
            ],
        }

    def test_generated_python_runs_without_mina_runtime_or_json_descriptors(self):
        files = engine_python_files(self.project(), {'dev': [{'key': 'x', 'value': 1, 'data_type': 'integer'}, {'key': 'kafka.servers', 'value': 'localhost:9092', 'data_type': 'string'}]})
        self.assertTrue(all(name.endswith('.py') for name in files if not name.startswith(('legal/', '.dockerignore'))))
        self.assertIn('legal/SBOM.cdx.json',files)
        self.assertNotIn('mina_dsl.py', '\n'.join(files))
        self.assertNotIn(b'${', files['application/config.py'])
        self.assertIn(b'def make_step_',files['application/tasks/task_0_main.py'])
        self.assertIn('application/engine/kafka_payload.py',files)
        self.assertIn('application/engine/faults.py',files)
        for removed in ('core','connectors','activities','inbound_http'):
            self.assertNotIn(f'application/{removed}.py',files)
        self.assertFalse(any(name.startswith('application/native/') for name in files))
        with tempfile.TemporaryDirectory() as folder:
            for name, body in files.items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import run_task
                result = asyncio.run(run_task('main', {'value': 42}, 'dev'))
                self.assertEqual(result['count'], 1)
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_advanced_payload_logging_honors_default_property_and_activity_override(self):
        project = {'id': 'logging', 'name': 'Logging', 'tasks': [{
            'id': 'main', 'name': 'Main', 'kind': 'subtask', 'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'e', 'type': 'end', 'name': 'End', 'config': {'advanced': {'logPayload': False}}},
            ], 'transitions': [{'source': 's', 'target': 'e'}],
        }]}
        command = ('import asyncio,logging,sys;sys.path.insert(0,sys.argv[1]);'
                   'logging.basicConfig(level=logging.INFO);from application.main import run_task;'
                   'asyncio.run(run_task("main", {"xml": "<order/>"}, sys.argv[2]))')
        profiles = {'local': [], 'qa': [{'key': 'advanced.logPayload', 'value': True, 'data_type': 'boolean'}]}
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'logging.pympkg'
            with zipfile.ZipFile(archive, 'w') as package:
                for name, body in engine_python_files(project, profiles).items():
                    package.writestr(name, body)
            for profile in profiles:
                with self.subTest(profile=profile):
                    child = subprocess.run([sys.executable, '-c', command, str(archive), profile], cwd=directory,
                                           capture_output=True, text=True, timeout=30)
                    self.assertEqual(child.returncode, 0, child.stderr)
                    if profile == 'qa':
                        self.assertIn('Start input payload: <order/>', child.stderr)
                        self.assertIn('Start output payload: <order/>', child.stderr)
                        self.assertNotIn('End input payload', child.stderr)
                    else:
                        self.assertNotIn('payload: ', child.stderr)

    def test_generated_python_resolves_concise_connection_property_references(self):
        """`${connections.*}` remains valid in Engine Python deployments."""
        project = self.project()
        project['resources'][0]['config']['bootstrapServers'] = '${connections.kafka.bootstrapServers}'
        files = engine_python_files(project, {'dev': [
            {'key': 'connections.kafka.bootstrapServers', 'value': 'broker-a:9092', 'data_type': 'string'},
        ]})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.config import environment
                from application.main import RUNTIME
                properties, resources = environment('dev')
                self.assertEqual(RUNTIME.resolve(resources['k1'].config['bootstrapServers'], {'properties':properties}), 'broker-a:9092')
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_minimal_project_links_only_structural_runtime(self):
        project = self.project()
        project['resources'] = [{'id': 'unused-snowflake', 'type': 'snowflake', 'name': 'Unused', 'config': {'account': 'unused'}}]
        project['schemas'] = [{'id': 'unused-schema', 'name': 'unused.xsd', 'content': '<schema/>'}]
        project['tasks'] = [{'id': 'main', 'name': 'Minimal', 'kind': 'starter', 'groups': [],
            'activities': [{'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                           {'id': 'e', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'e'}]}]
        files = engine_python_files(project, {'dev': [{'key': 'unused.value', 'value': 'discard-me', 'data_type': 'string'}]})
        self.assertNotIn('application/activities.py', files)
        self.assertNotIn('application/connectors.py', files)
        self.assertNotIn('application/inbound_http.py', files)
        self.assertFalse(any(name.startswith('application/native/') for name in files))
        self.assertIn(b"CAPABILITIES = ('structural',)", files['application/capabilities.py'])
        self.assertNotIn(b'unused-snowflake', files['application/config.py'])
        self.assertNotIn(b'unused.xsd', files['application/config.py'])
        self.assertNotIn(b'discard-me', files['application/config.py'])
        for unused in ('sap','snowflake','file_operations','kafka_payload','java_bridge'):
            self.assertNotIn('application/engine/'+unused+'.py',files)


    def test_artifact_linker_follows_resource_and_schema_dependencies(self):
        project = self.project()
        project['resources'] = [
            {'id': 'logical-db', 'type': 'jdbc', 'name': 'Logical DB', 'config': {'connectionId': 'physical-db'}},
            {'id': 'physical-db', 'type': 'jdbc', 'name': 'Physical DB', 'config': {'url': '${properties.db.url}'}},
            {'id': 'unused-db', 'type': 'jdbc', 'name': 'Unused DB', 'config': {'url': 'discard'}},
        ]
        project['schemas'] = [
            {'id': 'order', 'name': 'order.xsd', 'content': '<xs:include schemaLocation="common/types.xsd"/>'},
            {'id': 'types', 'name': 'types.xsd', 'content': '<xs:schema/>'},
            {'id': 'unused', 'name': 'unused.xsd', 'content': '<xs:schema/>'},
        ]
        project['tasks'] = [{'id': 'main', 'name': 'Linked', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'q', 'type': 'jdbc', 'name': 'Query', 'config': {'operation': 'query', 'resourceId': 'logical-db', 'schemaId': 'order'}},
                {'id': 'e', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'q'}, {'source': 'q', 'target': 'e'}]}]
        resources, schemas = compiler._project_artifact_closure(project)
        self.assertEqual([item['id'] for item in resources], ['logical-db', 'physical-db'])
        self.assertEqual([item['id'] for item in schemas], ['order', 'types'])

    def test_dynamic_schema_reference_conservatively_keeps_schema_options(self):
        project = self.project()
        project['resources'] = []
        project['schemas'] = [
            {'id': 'one', 'name': 'one.xsd', 'content': '<schema/>'},
            {'id': 'two', 'name': 'two.xsd', 'content': '<schema/>'},
        ]
        project['tasks'] = [{'id': 'main', 'name': 'Dynamic schema', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'p', 'type': 'xml', 'name': 'Parse', 'config': {'operation': 'parse', 'schemaId': '${properties.schema.id}'}},
                {'id': 'e', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'p'}, {'source': 'p', 'target': 'e'}]}]
        _, schemas = compiler._project_artifact_closure(project)
        self.assertEqual([item['id'] for item in schemas], ['one', 'two'])

    def test_as2_keeps_property_selected_trading_partner_profiles(self):
        project = self.project()
        project['resources'] = [
            {'id': 'partner-east', 'name': 'East', 'type': 'trading_partner', 'config': {}},
            {'id': 'partner-west', 'name': 'West', 'type': 'trading_partner', 'config': {}},
            {'id': 'unused-http', 'name': 'Unused HTTP', 'type': 'http', 'config': {}},
        ]
        project['tasks'][0]['activities'] = [{'id': 'lookup', 'name': 'Lookup', 'type': 'basic', 'config': {
            'operation': 'as2_lookup', 'resourceId': '${properties.as2.partner}',
        }}]
        resources, _ = compiler._project_artifact_closure(project)
        self.assertEqual([item['id'] for item in resources], ['partner-east', 'partner-west'])

    def test_linker_registry_covers_every_supported_studio_operation(self):
        compiler._validate_capability_registry()
        missing = [(kind, operation) for kind, operation in compiler.SUPPORTED
                   if compiler._activity_capabilities(kind, operation) is None]
        self.assertEqual(missing, [])
        catalog_path = Path(__file__).resolve().parents[1] / 'app' / 'ai_activity_catalog.json'
        catalog = json.loads(catalog_path.read_text(encoding='utf-8'))
        unmapped = [item['label'] for item in catalog
                    if item['type'] not in compiler.STRUCTURAL
                    and (item['type'], item['operation']) not in compiler.SUPPORTED]
        self.assertEqual(unmapped, [], 'Studio activities missing from Direct Python support')
        # Every Studio group type, including routed groups, runs in the engine.
        from app.models import GroupDefinition
        from typing import get_args
        self.assertEqual(compiler.SUPPORTED_GROUP_TYPES,
                         set(get_args(GroupDefinition.model_fields['type'].annotation)))

    def test_future_supported_operation_cannot_be_silently_omitted(self):
        future = ('future_connector', 'future_operation')
        compiler.SUPPORTED.add(future)
        try:
            with self.assertRaisesRegex(RuntimeError, 'future_connector/future_operation'):
                compiler._validate_capability_registry()
        finally:
            compiler.SUPPORTED.remove(future)

    def test_engine_python_invoke_the_configured_java_worker_from_python(self):
        project = {'id': 'java-worker', 'name': 'Java Worker', 'resources': [], 'tasks': [{
            'id': 'main', 'name': 'Main', 'kind': 'starter', 'transitions': [],
            'activities': [{'id': 'invoke', 'name': 'Invoke', 'type': 'java', 'config': {
                'operation': 'invoke', 'className': 'Example', 'method': 'run',
                'artifactPath': 'not-needed-for-worker.jar',
            }}],
        }]}
        generate = compiler.engine_python_files
        with self.subTest(generate=generate.__name__), tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            worker = root / 'external worker.py'
            worker.write_text('import json, sys\nrequest = json.load(sys.stdin)\n'
                                  'print(json.dumps({"methodReturnValue": request["payload"]["value"] + 1}))\n',
                              encoding='utf-8')
            args = [sys.executable, str(worker)]
            project['tasks'][0]['activities'][0]['config']['command'] = (
                subprocess.list2cmdline(args) if os.name == 'nt' else shlex.join(args))
            files = generate(project, {'local': []})
            self.assertTrue(any(name.endswith('/java_activity.py') for name in files))
            self.assertTrue(all(name.endswith('.py') or name.startswith('legal/') or name == '.dockerignore' for name in files))
            archive = root / 'workflow.pympkg'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
                for name, body in files.items():
                    bundle.writestr(name, body)
            env = {key: value for key, value in os.environ.items()
                   if key not in {'JAVA_WORKER_COMMAND', 'PYTHONPATH'}}
            for arguments in (['--check'], ['--task', 'main', '--input', '{"value": 41}']):
                result = subprocess.run([sys.executable, str(archive), *arguments], cwd=root,
                                        env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertEqual(json.loads(result.stdout).get('ready' if arguments == ['--check']
                                                              else 'methodReturnValue'),
                                 True if arguments == ['--check'] else 42)

    def test_inline_code_checks_the_toolchain_without_requiring_an_unused_artifact(self):
        project = {'tasks': [{'activities': [
            {'type': 'java', 'config': {'operation': 'invoke', 'sourceCode': 'class Example {}',
                                       'artifactPath': 'old.jar'}},
            {'type': 'python', 'config': {'operation': 'invoke', 'sourceCode': 'def run(value): return value',
                                         'artifactPath': 'old.py'}},
        ]}]}
        for mode in ('engine', 'direct'):
            checks, external = compiler.raw_python_requirements(project, mode=mode)
            self.assertEqual(external, [])
            toolchain = next(check for check in checks if check['name'] == 'Java Invoke toolchain')
            self.assertEqual(toolchain['executables'], ['java', 'javac'])

    def test_preflight_declares_each_linked_amqp_provider(self):
        project = {
            'properties': {'local': [{'key': 'amqp.broker', 'value': 'RabbitMQ'}],
                           'qa': [{'key': 'amqp.broker', 'value': 'AzureSB-1-0'}]},
            'resources': [
                {'type': 'amqp', 'config': {'mode': 'memory'}},
                {'type': 'amqp', 'config': {'brokerType': '${properties.amqp.broker}'}},
                {'type': 'amqp', 'config': {'brokerType': 'RabbitMQ', 'amqpVersion': 'AMQP-1-0'}},
            ],
            'tasks': [{'activities': [{'type': 'amqp', 'config': {'operation': 'send'}}]}],
        }
        for mode in ('engine', 'direct'):
            checks, _ = compiler.raw_python_requirements(project, mode=mode)
            modules = {check['name']: check['modules'] for check in checks}
            self.assertEqual(modules['RabbitMQ AMQP 0.9.1 client'], ['pika'])
            self.assertEqual(modules['Azure Service Bus AMQP client'], ['azure.servicebus', 'azure.identity'])
            self.assertEqual(modules['AMQP 1.0 client'], ['proton'])

    def test_preflight_declares_sftp_artifacts_and_property_bound_http2(self):
        for version in ('${properties.http.version}', '${http.version}'):
            project = {
                'properties': {'local': [{'key': 'http.version', 'value': '2'}]},
                'resources': [
                    {'type': 'http', 'config': {'httpVersion': version}},
                    {'type': 'sftp', 'config': {'knownHostsFile': '${properties.sftp.hosts}',
                                                'privateKeyPath': '/runtime/sftp.key'}},
                ],
                'tasks': [{'activities': [
                    {'type': 'soap', 'config': {'operation': 'service'}},
                    {'type': 'sftp', 'config': {'operation': 'get', 'privateKeyFile': '/runtime/override.key',
                                                'privateKeyPath': '/unused.key'}},
                ]}],
            }
            for mode in ('engine', 'direct'):
                with self.subTest(mode=mode, version=version):
                    checks, external = compiler.raw_python_requirements(project, mode=mode)
                    dependencies = {check['name']: check['modules'] for check in checks}
                    self.assertEqual(dependencies['HTTP/2'], ['h2'])
                    self.assertEqual(dependencies['HTTP/2 server'], ['hypercorn'])
                    self.assertEqual(dependencies['SFTP client'], ['paramiko'])
                    self.assertEqual(external, ['${properties.sftp.hosts}', '/runtime/override.key', '/runtime/sftp.key'])

    def test_preflight_resolves_artifacts_in_the_selected_profile(self):
        activity = {'id': 'invoke', 'name': 'Invoke', 'type': 'python', 'config': {
            'operation': 'invoke', 'function': 'run', 'artifactPath': '${properties.script.dir}/worker.py',
        }}
        profiles = {name: [{'key': 'script.dir', 'value': name, 'data_type': 'string'}]
                    for name in ('local', 'qa')}
        project = {'id': 'profile-check', 'name': 'Profile Check', 'resources': [], 'properties': profiles, 'tasks': [{
            'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [activity], 'transitions': [],
        }]}
        generate = compiler.engine_python_files
        with self.subTest(generate=generate.__name__), tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'qa').mkdir()
            (root / 'qa/worker.py').write_text('def run(payload): return 42\n', encoding='utf-8')
            archive = root / 'workflow.pympkg'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
                for name, body in generate(project, profiles).items():
                    bundle.writestr(name, body)
            env = {key: value for key, value in os.environ.items()
                   if key not in {'MINA_ENVIRONMENT', 'MINA_SECRET_FILE', 'MINA_SECRET_VALUES', 'script.dir', 'PYTHONPATH'}}

            def launch(*args, overrides=None):
                return subprocess.run([sys.executable, str(archive), *args], cwd=root,
                                      env={**env, **(overrides or {})}, capture_output=True, text=True, timeout=30)

            for args, overrides, expected_status in (
                (['--check'], {}, 2),
                (['--check', '--environment', 'qa'], {}, 0),
                (['--environment', 'qa', '--check'], {}, 0),
                (['--check'], {'MINA_ENVIRONMENT': 'qa'}, 0),
                (['--check'], {'MINA_SECRET_VALUES': '{"script.dir":"qa"}'}, 0),
                (['--check', '--environment', 'missing'], {}, 2),
            ):
                result = launch(*args, overrides=overrides)
                self.assertEqual(result.returncode, expected_status, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)['ready'], expected_status == 0)
            result = launch('--environment', 'qa', '--task', 'main')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['result'], 42)

    def test_capability_linking_does_not_depend_on_project_or_task_identity(self):
        first = self.project()
        second = self.project()
        second['id'] = 'customer-created-project-947'
        second['name'] = 'Unseen customer application'
        for index, task in enumerate(second['tasks']):
            task['name'] = f'Arbitrary task {index}'
        self.assertEqual(compiler._project_capabilities(first), compiler._project_capabilities(second))

    def test_unsupported_semantics_are_rejected(self):
        project = self.project()
        project['tasks'][0]['groups'] = [{'id': 'g', 'type': 'transaction_jdbc'}]
        with self.assertRaisesRegex(ValueError, 'loop is empty'):
            engine_python_files(project, {'dev': []})

    def test_engine_archive_runs_as_zip_and_as_script_without_source_edits(self):
        files = engine_python_files(self.project(), {'dev': [
            {'key': 'kafka.servers', 'value': 'localhost:9092', 'data_type': 'string'},
        ]})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive_path = root / 'example.pympkg'
            with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_DEFLATED) as archive:
                for name, body in files.items():
                    archive.writestr(name, body)
            args = ['--task', 'main', '--input', '{"value":42}']
            result = subprocess.run([sys.executable, str(archive_path), *args], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['count'], 1)
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(root / 'unpacked')
            script = subprocess.run([sys.executable, str(root / 'unpacked' / 'run.py'), *args], capture_output=True, text=True, timeout=20)
            self.assertEqual(script.returncode, 0, script.stderr)
            self.assertEqual(json.loads(script.stdout)['count'], 1)
            for entry in (archive_path, root / 'unpacked' / 'run.py'):
                with self.subTest(isolated=entry.name):
                    isolated = subprocess.run([sys.executable, '-I', str(entry), *args], cwd=root,
                                              capture_output=True, text=True, timeout=20)
                    self.assertEqual(isolated.returncode, 0, isolated.stderr)
                    self.assertEqual(json.loads(isolated.stdout)['count'], 1)

            qualified = subprocess.run([sys.executable, str(root / 'unpacked' / 'run.py'), '--qualify-task', 'main', '--input', '{"value":42}', '--iterations', '5', '--concurrency', '2'], capture_output=True, text=True, timeout=20)
            self.assertEqual(qualified.returncode, 0, qualified.stderr)
            report = json.loads(qualified.stdout); self.assertTrue(report['passed']); self.assertEqual(report['iterations'], 5)

    def test_engine_archive_stays_idle_when_control_plane_stops_all_starters(self):
        files = engine_python_files(self.project(), {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            for name, contents in files.items():
                target = Path(folder) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(contents)
            code = '''
import asyncio, os
from application.main import run_application

async def verify():
    os.environ.pop('MINA_DEPLOYMENT_ID', None)
    os.environ['MINA_ENABLED_STARTERS'] = '[]'
    try:
        await run_application()
    except ValueError as error:
        assert str(error) == 'No Starter Tasks are enabled'
    else:
        raise AssertionError('Standalone invocation should report the empty starter selection')
    os.environ['MINA_DEPLOYMENT_ID'] = 'synthetic-deployment'
    try:
        await asyncio.wait_for(run_application(), timeout=.1)
    except TimeoutError:
        return
    raise AssertionError('A managed deployment must stay idle')

asyncio.run(verify())
'''
            result = subprocess.run([sys.executable, '-c', code], cwd=folder, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_engine_connector_adapters_execute_ems_and_sap_parser(self):
        project = self.project()
        project['resources'] = [
            {'id': 'ems', 'type': 'ems', 'name': 'Memory EMS', 'config': {'mode': 'memory'}},
            {'id': 'sap', 'type': 'sap', 'name': 'Mock SAP', 'config': {'mode': 'mock'}},
        ]
        project['tasks'] = [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'send', 'type': 'ems', 'name': 'Send', 'config': {'operation': 'send', 'resourceId': 'ems', 'destination': 'orders', 'message': '${input.value}'}},
                {'id': 'recv', 'type': 'ems', 'name': 'Receive', 'config': {'operation': 'queue_receiver', 'resourceId': 'ems', 'destination': 'orders', 'receiveTimeout': 100}},
                {'id': 'parse', 'type': 'sap', 'name': 'Parse', 'config': {'operation': 'idoc_parser', 'resourceId': 'sap', 'payload': '<IDOC><EDI_DC40><IDOCTYP>ORDERS05</IDOCTYP></EDI_DC40></IDOC>'}},
                {'id': 'e', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': a, 'target': b} for a, b in [('s', 'send'), ('send', 'recv'), ('recv', 'parse'), ('parse', 'e')]]}]
        files = engine_python_files(project, {'dev': []})
        self.assertIn('application/engine/sap.py', files)
        self.assertIn('application/engine/java_bridge.py', files)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main', '--input', '{"value":"hello"}'], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('SAPIDoc', json.loads(result.stdout))

    def test_ems_starter_receives_events_without_manual_run(self):
        project = self.project()
        project['resources'] = [{'id': 'ems', 'type': 'ems', 'name': 'Memory EMS', 'config': {'mode': 'memory'}}]
        project['tasks'] = [{'id': 'main', 'name': 'Receiver', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'start', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'recv', 'type': 'ems', 'name': 'Receive', 'config': {'operation': 'queue_receiver', 'resourceId': 'ems', 'destination': 'orders', 'receiveTimeout': 50}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 'start', 'target': 'recv'}, {'source': 'recv', 'target': 'end'}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import RUNTIME, run_application, prepare
                seen = []
                original = RUNTIME.run
                async def record(*args, **kwargs):
                    seen.append(kwargs['event_output']['body'])
                    return await original(*args, **kwargs)
                RUNTIME.run = record
                async def exercise():
                    ctx = {'resources':{'ems':prepare('dev').resources[0]},'last':{}}
                    runner = asyncio.create_task(run_application('dev'))
                    for body in ['first','second']:
                        await RUNTIME.messaging('ems',{'operation':'send','destination':'orders','resourceId':'ems','message':body},ctx)
                    for _ in range(100):
                        if len(seen)==2: break
                        await asyncio.sleep(.01)
                    runner.cancel()
                    await asyncio.gather(runner, return_exceptions=True)
                asyncio.run(exercise())
                self.assertEqual(seen, ['first','second'])
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_if_group_compiles_to_engine_python_condition(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Conditional', 'kind': 'starter',
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'assign', 'type': 'basic', 'name': 'Assign', 'config': {'operation': 'assign', 'variable': 'flag', 'value': 'yes'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'assign'}, {'source': 'assign', 'target': 'end'}],
            'groups': [{'id': 'if1', 'name': 'If', 'type': 'if', 'member_activity_ids': ['assign'], 'config': {'condition': '${input.enabled} == true'}}]}]
        files = engine_python_files(project, {'dev': []})
        source = files['application/tasks/task_0_main.py']
        self.assertIn(b'${input.enabled} == true', source)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            for enabled, expected in [(True, {'name': 'flag', 'value': 'yes'}), (False, {'enabled': False})]:
                result = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main', '--input', json.dumps({'enabled': enabled})], capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)

    def test_parallel_success_branches_compile_to_asyncio_gather(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Fan Out', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'a', 'type': 'basic', 'name': 'A', 'config': {'operation': 'assign', 'variable': 'branch', 'value': 'A'}},
                {'id': 'b', 'type': 'basic', 'name': 'B', 'config': {'operation': 'assign', 'variable': 'branch', 'value': 'B'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'a'}, {'source': 's', 'target': 'b'},
                            {'source': 'a', 'target': 'end'}, {'source': 'b', 'target': 'end'}]}]
        files = engine_python_files(project, {'dev': []})
        self.assertEqual(files['application/tasks/task_0_main.py'].count(b'success('),4)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main'], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {'name': 'branch', 'value': 'B'})

    def test_iterate_group_uses_current_element_and_accumulates(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Iterate', 'kind': 'starter',
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'work', 'type': 'basic', 'name': 'Work', 'config': {'operation': 'assign', 'variable': 'item', 'value': '${vars.currentElement}'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {'inputMappings': {'result': '${vars.processed}'}}}],
            'transitions': [{'source': 's', 'target': 'work'}, {'source': 'work', 'target': 'end'}],
            'groups': [{'id': 'items', 'name': 'Items', 'type': 'iterate', 'member_activity_ids': ['work'],
                        'config': {'source': '${input.orders}', 'accumulateOutput': True, 'accumulatorVariable': 'processed'}}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main', '--input', '{"orders":["A","B"]}'], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), [{'name': 'item', 'value': 'A'}, {'name': 'item', 'value': 'B'}])

    def test_repeat_group_emits_bounded_python_loop(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Repeat', 'kind': 'starter',
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'work', 'type': 'basic', 'name': 'Work', 'config': {'operation': 'assign', 'variable': 'seen', 'value': '${vars.index}'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {'inputMappings': {'result': '${vars.seen}'}}}],
            'transitions': [{'source': 's', 'target': 'work'}, {'source': 'work', 'target': 'end'}],
            'groups': [{'id': 'repeat', 'name': 'Repeat', 'type': 'repeat', 'member_activity_ids': ['work'],
                        'config': {'condition': '${vars.index} >= 3', 'maxIterations': 5}}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main'], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), 3)

    def test_jdbc_transaction_group_commits_and_rolls_back_same_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = root / 'orders.db'
            conn = sqlite3.connect(database)
            try:
                conn.execute('CREATE TABLE orders (value TEXT)')
                conn.commit()
            finally:
                conn.close()
            for failing in (False, True):
                project = self.project()
                project['resources'] = [{'id': 'db', 'type': 'jdbc', 'name': 'DB', 'config': {'driver': 'sqlite', 'url': str(database)}}]
                project['tasks'] = [{'id': 'main', 'name': 'Transaction', 'kind': 'starter',
                    'activities': [
                        {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                        {'id': 'insert', 'type': 'jdbc', 'name': 'Insert', 'config': {'operation': 'insert', 'resourceId': 'db', 'SqlStatement': "INSERT INTO orders(value) VALUES ('rollback')" if failing else "INSERT INTO orders(value) VALUES ('commit')"}},
                        {'id': 'next', 'type': 'throw' if failing else 'log', 'name': 'Next', 'config': {'message': 'failed' if failing else 'ok'}},
                        {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
                    'transitions': [{'source': 's', 'target': 'insert'}, {'source': 'insert', 'target': 'next'}, {'source': 'next', 'target': 'end'}],
                    'groups': [{'id': 'tx', 'type': 'transaction_jdbc', 'name': 'Transaction', 'member_activity_ids': ['insert', 'next'], 'config': {'resourceId': 'db'}}]}]
                files = engine_python_files(project, {'dev': []})
                export_root = root / ('failure' if failing else 'success')
                for name, body in files.items():
                    path = export_root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(body)
                result = subprocess.run([sys.executable, str(export_root / 'run.py'), '--task', 'main'], capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode != 0, failing, result.stderr)
            conn = sqlite3.connect(database)
            try:
                values = [row[0] for row in conn.execute('SELECT value FROM orders')]
            finally:
                conn.close()
            self.assertEqual(values, ['commit'])

    def test_critical_section_serializes_concurrent_generated_tasks(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Critical', 'kind': 'starter',
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'work', 'type': 'basic', 'name': 'Work', 'config': {'operation': 'sleep', 'duration': 100, 'unit': 'milliseconds'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'work'}, {'source': 'work', 'target': 'end'}],
            'groups': [{'id': 'lock', 'type': 'critical_section', 'name': 'Locked', 'member_activity_ids': ['work'], 'config': {'lockName': 'orders'}}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import run_task
                started = time.monotonic()
                async def concurrent_runs():
                    return await asyncio.gather(run_task('main', {}, 'dev'), run_task('main', {}, 'dev'))
                asyncio.run(concurrent_runs())
                self.assertGreaterEqual(time.monotonic() - started, .18)
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_repeat_on_error_retries_generated_body_from_property(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Retry', 'kind': 'starter',
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'work', 'type': 'basic', 'name': 'Work', 'config': {'operation': 'assign', 'variable': 'done', 'value': True}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'work'}, {'source': 'work', 'target': 'end'}],
            'groups': [{'id': 'retry', 'type': 'repeat_on_error', 'name': 'Retry', 'member_activity_ids': ['work'],
                        'config': {'stopCondition': '${vars.index} >= 5', 'retryCount': '${properties.retryCount}', 'retryIntervalSeconds': 0}}]}]
        files = engine_python_files(project, {'dev': [{'key': 'retryCount', 'value': 3, 'data_type': 'integer'}]})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import run_task
                from application.main import RUNTIME
                original = RUNTIME.execute_with_policy
                attempts = []
                async def flaky(activity, ctx):
                    if activity.id == 'work':
                        attempts.append(ctx['vars'].get('index'))
                        if len(attempts) < 3: raise RuntimeError('temporary')
                    return await original(activity, ctx)
                RUNTIME.execute_with_policy = flaky
                result = asyncio.run(run_task('main', {}, 'dev'))
                self.assertEqual(result, {'name': 'done', 'value': True})
                self.assertEqual(attempts, [1, 2, 3])
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_nested_if_groups_compile_without_runtime_descriptors(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Nested', 'kind': 'starter',
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'outer_a', 'type': 'basic', 'name': 'Outer A', 'config': {'operation': 'assign', 'variable': 'a', 'value': 1}},
                {'id': 'inner_work', 'type': 'basic', 'name': 'Inner', 'config': {'operation': 'assign', 'variable': 'inner', 'value': 2}},
                {'id': 'outer_b', 'type': 'basic', 'name': 'Outer B', 'config': {'operation': 'assign', 'variable': 'b', 'value': 3}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'outer_a'}, {'source': 'outer_a', 'target': 'inner_work'},
                            {'source': 'inner_work', 'target': 'outer_b'}, {'source': 'outer_b', 'target': 'end'}],
            'groups': [
                {'id': 'outer', 'type': 'if', 'name': 'Outer', 'member_activity_ids': ['outer_a', 'inner', 'outer_b'], 'config': {'condition': '${input.outer}'}},
                {'id': 'inner', 'type': 'if', 'name': 'Inner', 'parent_group_id': 'outer', 'member_activity_ids': ['inner_work'], 'config': {'condition': '${input.inner}'}}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:

                from application.tasks.task_0_main import run
                for values, expected in [({'outer': False, 'inner': True}, set()),
                                         ({'outer': True, 'inner': False}, {'outer_a', 'outer_b'}),
                                         ({'outer': True, 'inner': True}, {'outer_a', 'inner_work', 'outer_b'})]:
                    result = asyncio.run(run(values))
                    self.assertEqual(set(result.activity_outputs) - {'s','end'}, expected)
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_client_acknowledge_requeues_failed_delivery_and_confirms_success(self):
        project = self.project()
        project['resources'] = [{'id': 'ems', 'type': 'ems', 'name': 'Memory EMS', 'config': {'mode': 'memory'}}]
        project['tasks'] = [{'id': 'main', 'name': 'Receiver', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'recv', 'type': 'ems', 'name': 'Receive', 'config': {'operation': 'queue_receiver', 'resourceId': 'ems', 'destination': 'orders', 'acknowledgeMode': 'Client', 'receiveTimeout': 50}},
                {'id': 'confirm', 'type': 'confirm', 'name': 'Confirm', 'config': {'operation': 'acknowledge', 'inputMappings': {'ackId': '${activities.recv.output.ackId}'}}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 'recv', 'target': 'confirm'}, {'source': 'confirm', 'target': 'end'}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import RUNTIME,run_application,prepare
                attempts = []
                original = RUNTIME.execute_with_policy
                async def flaky(activity, ctx):
                    if activity.id == 'confirm':
                        attempts.append(ctx['last']['body'])
                        if len(attempts)==1: raise RuntimeError('temporary')
                    return await original(activity, ctx)
                RUNTIME.execute_with_policy=flaky
                async def exercise():
                    ctx={'resources':{'ems':prepare('dev').resources[0]}, 'last':'order-1'}
                    await RUNTIME.messaging('ems',{'resourceId':'ems','operation':'send','destination':'orders'},ctx)
                    runner = asyncio.create_task(run_application('dev'))
                    for _ in range(250):
                        if len(attempts)==2 and not RUNTIME.acknowledgements:break
                        await asyncio.sleep(.01)
                    runner.cancel()
                    await asyncio.gather(runner, return_exceptions=True)
                asyncio.run(exercise())
                self.assertEqual(attempts,['order-1','order-1'])
                self.assertFalse(RUNTIME.acknowledgements)
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_sap_early_confirm_ignores_unavailable_generic_ack_mapping(self):
        project = self.project()
        project['resources'] = [{'id': 'sap', 'type': 'sap', 'name': 'SAP', 'config': {'mode': 'mock'}}]
        project['tasks'] = [{'id': 'main', 'name': 'Inbound', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'recv', 'type': 'sap', 'name': 'IDoc Listener', 'config': {'operation': 'idoc_listener', 'resourceId': 'sap'}},
                {'id': 'confirm', 'type': 'confirm', 'name': 'Confirm', 'config': {
                    'operation': 'acknowledge', 'failIfMissing': True,
                    'inputMappings': {'ackId': '${IDoc-Parser.ackId}'}}}],
            'transitions': [{'source': 'recv', 'target': 'confirm'}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import RUNTIME,prepare
                from application.engine.sap import sap_adapter
                ctx={'transport':{'listenerKey':'listener-1','deliveryId':'delivery-1'},'properties':{},'last':{},'input':{},'vars':{}}
                with patch.object(sap_adapter,'acknowledge_idoc') as ack:
                    result=asyncio.run(RUNTIME.execute_with_policy(prepare('dev').tasks[0].activities[1],ctx))
                    self.assertTrue(result['confirmed'])
                    ack.assert_called_once_with('listener-1','delivery-1',True)
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_sap_inbound_delivery_is_acknowledged_after_generated_flow(self):
        project = self.project()
        project['resources'] = [{'id': 'sap', 'type': 'sap', 'name': 'SAP', 'config': {'mode': 'mock'}}]
        project['tasks'] = [{'id': 'main', 'name': 'Inbound', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'recv', 'type': 'sap', 'name': 'IDoc Listener', 'config': {'operation': 'idoc_listener', 'resourceId': 'sap', 'messagingSource': 'NoMessaging'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 'recv', 'target': 'end'}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import run_application,RUNTIME
                from application.engine.sap import sap_adapter
                class FakeSap:
                    def __init__(self): self.received = 0; self.decisions = []
                    async def receive_idoc(self, cfg):
                        self.received += 1
                        if self.received > 2: await asyncio.Event().wait()
                        return {'received': True, 'payload': '<IDOC/>', '_sequence': self.received, '_sapDeliveryId': f'd{self.received}', '_sapListenerKey': 'listener'}
                    def acknowledge_idoc(self, listener_key, delivery_id, success):
                        self.decisions.append((delivery_id, success))
                        if success:
                            time.sleep(.05)
                    def close_all(self): pass
                fake = FakeSap()
                sap_adapter.receive_idoc=fake.receive_idoc
                sap_adapter.acknowledge_idoc=fake.acknowledge_idoc
                original=RUNTIME.run
                async def flaky(*args, **kwargs):
                    if kwargs['event_output']['_sequence']==1: raise RuntimeError('temporary')
                    return await original(*args, **kwargs)
                RUNTIME.run=flaky
                async def exercise():
                    runner = asyncio.create_task(run_application('dev'))
                    for _ in range(250):
                        if len(fake.decisions) == 2: break
                        await asyncio.sleep(.01)
                    runner.cancel()
                    try: await runner
                    except asyncio.CancelledError: pass
                asyncio.run(exercise())
                self.assertEqual(fake.decisions, [('d1', False), ('d2', True)])
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_scheduler_starter_runs_once_from_generated_python(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Scheduled', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'schedule', 'type': 'timer', 'name': 'Scheduler', 'config': {'operation': 'schedule', 'runOnceOnLocalStart': True, 'scheduleMode': 'dateTime'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 'schedule', 'target': 'end'}]}]
        files = engine_python_files(project, {'local': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import run_application
                result = asyncio.run(run_application('local'))
                self.assertIsNone(result)
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'):
                        sys.modules.pop(name)

    def test_global_catch_routes_fault_into_engine_python_task(self):
        project = self.project()
        project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Catches', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'throw', 'type': 'throw', 'name': 'Throw', 'config': {
                    'message': 'boom', 'code': 'REJECTED', 'errorType': 'OrderFault', 'details': '{"reason":"demo"}'}},
                {'id': 'catch', 'type': 'catch', 'name': 'Catch', 'config': {'catchAll': False, 'errorCode': 'REJECTED'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {'inputMappings': {'result': '${catch}'}}}],
            'transitions': [{'source': 's', 'target': 'throw'}, {'source': 'catch', 'target': 'end'}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main'], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            fault = json.loads(result.stdout)
            self.assertEqual(fault['message'], 'boom')
            self.assertEqual(fault['code'], 'REJECTED')
            self.assertEqual(fault['type'], 'OrderFault')
            self.assertEqual(fault['details'], {'reason': 'demo'})

    def test_engine_general_data_activities_and_runtime_preflight(self):
        with tempfile.TemporaryDirectory() as folder:
            output_file = Path(folder) / 'payload.json'
            project = self.project()
            project['resources'] = []
            project['tasks'] = [{'id': 'main', 'name': 'Portable Data', 'kind': 'starter', 'groups': [],
                'activities': [
                    {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                    {'id': 'write', 'type': 'file', 'name': 'Write', 'config': {'operation': 'write', 'path': str(output_file), 'textContent': '{"name":"mina"}', 'overwrite': True}},
                    {'id': 'read', 'type': 'file', 'name': 'Read', 'config': {'operation': 'read', 'path': str(output_file)}},
                    {'id': 'parse', 'type': 'json', 'name': 'Parse', 'config': {'operation': 'parse', 'inputMappings': {'jsonString': '${activities.read.output.textContent}'}}},
                    {'id': 'map', 'type': 'mapper', 'name': 'Map', 'config': {'mappings': [{'target': 'upperName', 'source': 'upper(activities.parse.output.name)'}]}},
                    {'id': 'end', 'type': 'end', 'name': 'End', 'config': {'inputMappings': {'result': '${activities.map.output.upperName}'}}}],
                'transitions': [{'source': 's', 'target': 'write'}, {'source': 'write', 'target': 'read'},
                                {'source': 'read', 'target': 'parse'}, {'source': 'parse', 'target': 'map'}, {'source': 'map', 'target': 'end'}]}]
            files = engine_python_files(project, {'dev': []})
            root = Path(folder) / 'export'
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            run = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main'], capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout), 'MINA')
            check = subprocess.run([sys.executable, str(root / 'run.py'), '--check'], capture_output=True, text=True, timeout=20)
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertTrue(json.loads(check.stdout)['ready'])

    def test_engine_export_declares_optional_connector_dependencies(self):
        project = self.project()
        project['tasks'][0]['activities'].insert(1, {'id': 'excel', 'type': 'excel', 'name': 'Excel', 'config': {'operation': 'read', 'filePath': 'orders.xlsx'}})
        project['tasks'][0]['transitions'] = [{'source': 's', 'target': 'excel'}, {'source': 'excel', 'target': 'c'},
                                              {'source': 'c', 'target': 'p'}, {'source': 'p', 'target': 'r'}, {'source': 'r', 'target': 'e'}]
        files = engine_python_files(project, {'dev': []})
        requirements = files['application/requirements.py'].decode()
        self.assertIn('openpyxl', requirements)
        self.assertNotIn('aiokafka', requirements)  # in-memory connectors need no third-party client
        self.assertIn('python -m pip install', requirements)

        project['resources'][0]['config']['mode'] = 'external'
        for mode, module in (('engine', 'confluent_kafka'), ('direct', 'confluent_kafka')):
            with self.subTest(mode=mode):
                checks, _ = compiler.python_archive_requirements(project, mode)
                kafka, = [check for check in checks if check['name'] == 'Kafka client']
                self.assertEqual(kafka['modules'], [module])

    def test_inbound_rest_starter_hosts_generated_application(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0)); port = probe.getsockname()[1]
        project = self.project()
        project['resources'] = [{'id': 'http', 'type': 'http', 'name': 'Inbound', 'config': {'host': '127.0.0.1', 'port': port}}]
        project['tasks'] = [{'id': 'main', 'name': 'Inbound REST', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'listen', 'type': 'rest', 'name': 'Receive', 'config': {'operation': 'receiver', 'resourceId': 'http', 'path': '/orders/{orderId}', 'methods': 'POST'}},
                {'id': 'respond', 'type': 'http_response', 'name': 'Respond', 'config': {'operation': 'response', 'statusCode': 201, 'inputMappings': {'body': '${activities.listen.output.body}'}}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 'listen', 'target': 'respond'}, {'source': 'respond', 'target': 'end'}]}]
        files = engine_python_files(project, {'local': []})
        self.assertNotIn('application/inbound_http.py', files)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            self.assertIn('application/engine/http_server.py',files)
            process = subprocess.Popen([sys.executable, str(root / 'run.py'), '--environment', 'local'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                response = None
                for _ in range(100):
                    try:
                        request = urllib.request.Request(f'http://127.0.0.1:{port}/orders/42', data=b'{"name":"Ada"}', headers={'Content-Type': 'application/json'}, method='POST')
                        response = urllib.request.urlopen(request, timeout=1); break
                    except Exception: time.sleep(.05)
                self.assertIsNotNone(response, process.stderr.read() if process.poll() is not None else 'listener did not become ready')
                self.assertEqual(response.status, 201)
                self.assertEqual(json.loads(response.read()), {'name': 'Ada'})
            finally:
                process.terminate()
                try: process.wait(timeout=5)
                except subprocess.TimeoutExpired: process.kill()
                if process.stdout: process.stdout.close()
                if process.stderr: process.stderr.close()

    def test_mixed_nested_foreach_and_critical_group_executes(self):
        project = self.project(); project['resources'] = []
        project['tasks'] = [{'id': 'main', 'name': 'Nested Mixed', 'kind': 'starter',
            'activities': [
                {'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                {'id': 'work', 'type': 'basic', 'name': 'Work', 'config': {'operation': 'assign', 'variable': 'seen', 'value': '${vars.currentElement}'}},
                {'id': 'after', 'type': 'log', 'name': 'After', 'config': {'message': 'iteration'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {'inputMappings': {'result': '${vars.seen}'}}}],
            'transitions': [{'source': 's', 'target': 'work'}, {'source': 'work', 'target': 'after'}, {'source': 'after', 'target': 'end'}],
            'groups': [
                {'id': 'outer', 'type': 'for_each', 'name': 'Every order', 'member_activity_ids': ['inner', 'after'], 'config': {'collection': '${input.orders}'}},
                {'id': 'inner', 'type': 'critical_section', 'name': 'Locked order', 'parent_group_id': 'outer', 'member_activity_ids': ['work'], 'config': {'lockName': 'orders'}}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            result = subprocess.run([sys.executable, str(root / 'run.py'), '--raw-output', '--task', 'main', '--input', '{"orders":["A","B"]}'], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), 'B')

    def test_sap_listener_reads_memory_kafka_in_direct_runtime(self):
        project = self.project()
        project['resources'] = [{'id': 'sap', 'type': 'sap', 'name': 'SAP', 'config': {'mode': 'mock'}},
                                {'id': 'kafka', 'type': 'kafka', 'name': 'Kafka', 'config': {'mode': 'memory'}}]
        project['tasks'] = [{'id': 'main', 'name': 'SAP Kafka', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'listen', 'type': 'sap', 'name': 'IDoc Listener', 'config': {'operation': 'idoc_listener', 'resourceId': 'sap', 'messagingSource': '${properties.sap.source}', 'messagingResourceId': '${properties.sap.broker}', 'messagingDestination': 'sap.idoc'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 'listen', 'target': 'end'}]}]
        profiles = {'dev': [{'key': 'sap.source', 'value': 'Kafka'}, {'key': 'sap.broker', 'value': 'kafka'}]}
        files = engine_python_files(project, profiles)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import RUNTIME,prepare
                from application.config import environment
                properties,resources=environment('dev')
                async def exercise():
                    ctx={'resources':resources,'last':'IDOC-FLAT','properties':properties,'input':{},'context':{},'vars':{}}
                    await RUNTIME.messaging('kafka',{'operation':'publish','topic':'sap.idoc','resourceId':'kafka'},ctx)
                    return await RUNTIME.execute_with_policy(prepare('dev').tasks[0].activities[0],ctx)
                result=asyncio.run(exercise())
                result = asyncio.run(asyncio.wait_for(exercise(), timeout=5))
                self.assertEqual(result['payload'], 'IDOC-FLAT')
                self.assertEqual(result['messagingSource'], 'KAFKA')
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'): sys.modules.pop(name)

    def test_event_starter_accepts_legacy_null_success_transition(self):
        project = self.project()
        project['resources'] = [{'id': 'sap', 'type': 'sap', 'name': 'SAP', 'config': {'mode': 'mock'}}]
        project['tasks'] = [{'id': 'main', 'name': 'Legacy SAP Starter', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'listen', 'type': 'sap', 'name': 'IDoc Listener', 'config': {'operation': 'idoc_listener', 'resourceId': 'sap', 'messagingSource': 'Kafka'}},
                {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 'listen', 'target': 'end', 'type': None}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.config import environment
                from application.main import RUNTIME,prepare
                payload={'IDocXML':'<IDOC/>','documentNumber':'1'}
                result=asyncio.run(RUNTIME.run(prepare('dev').tasks[0],payload,entry_activity_id='listen',event_output=payload))
                self.assertEqual(result.output,payload)
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'): sys.modules.pop(name)

    def test_event_starter_routes_injected_payload_through_conditions(self):
        project = self.project()
        project['resources'] = [{'id': 'sap', 'type': 'sap', 'name': 'SAP', 'config': {'mode': 'mock'}}]
        project['tasks'] = [{'id': 'main', 'name': 'Conditional SAP Starter', 'kind': 'starter', 'groups': [],
            'activities': [
                {'id': 'listen', 'type': 'sap', 'name': 'IDoc Listener', 'config': {'operation': 'idoc_listener', 'resourceId': 'sap', 'messagingSource': 'Kafka'}},
                {'id': 'accepted', 'type': 'end', 'name': 'Accepted', 'config': {}},
                {'id': 'rejected', 'type': 'end', 'name': 'Rejected', 'config': {}}],
            'transitions': [
                {'source': 'listen', 'target': 'accepted', 'type': 'success_condition', 'condition': '${last.accepted}'},
                {'source': 'listen', 'target': 'rejected', 'type': 'success_no_match'}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.config import environment
                from application.main import RUNTIME,prepare
                for accepted in [True,False]:
                    payload={'accepted':accepted}
                    result=asyncio.run(RUNTIME.run(prepare('dev').tasks[0],payload,entry_activity_id='listen',event_output=payload))
                    self.assertEqual(set(result.activity_outputs),{'listen','accepted' if accepted else 'rejected'})
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'): sys.modules.pop(name)

    def test_jms_request_reply_round_trip_uses_reply_destination_and_correlation(self):
        project = self.project()
        project['resources'] = [{'id': 'jms', 'type': 'jms', 'name': 'JMS', 'config': {'mode': 'memory'}}]
        project['tasks'] = [{'id': 'main', 'name': 'Request', 'kind': 'starter', 'groups': [],
            'activities': [{'id': 's', 'type': 'start', 'name': 'Start', 'config': {}},
                           {'id': 'send', 'type': 'jms', 'name': 'Send', 'config': {'operation': 'send_message', 'resourceId': 'jms', 'destination': 'orders'}},
                           {'id': 'request', 'type': 'jms', 'name': 'Request Reply', 'config': {'operation': 'request_reply', 'resourceId': 'jms', 'destination': 'orders'}},
                           {'id': 'wait', 'type': 'jms', 'name': 'Wait Request', 'config': {'operation': 'wait_request', 'resourceId': 'jms', 'destination': 'orders'}},
                           {'id': 'reply', 'type': 'jms', 'name': 'Reply', 'config': {'operation': 'reply_message', 'resourceId': 'jms'}},
                           {'id': 'end', 'type': 'end', 'name': 'End', 'config': {}}],
            'transitions': [{'source': 's', 'target': 'send'}, {'source': 'send', 'target': 'end'}]}]
        files = engine_python_files(project, {'dev': []})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)
            sys.path.insert(0, folder)
            try:
                from application.main import RUNTIME,prepare
                async def exercise():
                    ctx={'resources':{'jms':prepare('dev').resources[0]},'last':{},'_deliveryScope':set()}
                    def call(op,body):
                        return RUNTIME.messaging('jms',dict(resourceId='jms',operation=op,destination='orders',receiveTimeout=2000,message=body),ctx)
                    request=asyncio.create_task(call('request_reply',{'orderId':42}))
                    incoming=await call('wait_request',{})
                    await call('reply_message',{'accepted':True})
                    return incoming, await request
                incoming, response = asyncio.run(exercise())
                self.assertEqual(incoming['body'], {'orderId': 42})
                self.assertEqual(response['body'], {'accepted': True})
                self.assertEqual(response['headers']['JMSCorrelationID'], incoming['correlationId'])
            finally:
                sys.path.remove(folder)
                for name in list(sys.modules):
                    if name == 'application' or name.startswith('application.'): sys.modules.pop(name)


if __name__ == '__main__':
    unittest.main()
