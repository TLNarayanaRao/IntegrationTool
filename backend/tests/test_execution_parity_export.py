"""Exported Python engine correctness: requirements, deployment values,
determinism, validation messages, diagnostics, qualification and the
per-step performance guards shared by Run, Debug and the export."""
import ast
import asyncio
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app.debugger import DebugManager
from app.models import Activity, EnvironmentProperty, Project, Transition
from app.raw_python import SUPPORTED, engine_python_files, python_archive_requirements
from app.runtime import WorkflowRuntime, snapshot_value
from tests.test_execution_parity_paths import act, chain, run_path, starter


def module_level_imports(source):
    """Third-party imports executed when a module loads (not guarded by try)."""
    found = set()

    def visit(nodes, guarded):
        for node in nodes:
            if isinstance(node, ast.Import) and not guarded:
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and not guarded and node.module:
                found.add(node.module)
            elif isinstance(node, ast.Try):
                visit(node.body, True)
                visit(node.orelse, guarded)
                visit(node.finalbody, guarded)
            elif isinstance(node, ast.If):
                visit(node.body, guarded)
                visit(node.orelse, guarded)

    visit(ast.parse(source).body, False)
    return {name.split('.')[0] for name in found}


def write_files(directory, files):
    for name, body in files.items():
        target = Path(directory, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)


def properties_project():
    task = starter('main', [act('start', 'start'),
                            act('end', 'end', inputMappings={'limit': '${properties.app.limit}',
                                                             'region': '${properties.app.region}',
                                                             'value': '${input.value}'})],
                   chain('start', 'end'))
    return Project(id='export-values', name='Export Values', tasks=[task], active_environment='dev',
                   properties={'dev': [EnvironmentProperty(key='app.limit', value=5, data_type='integer'),
                                       EnvironmentProperty(key='app.region', value='emea')]})


def exported(project):
    profiles = {name: [item.model_dump(mode='json') for item in values] for name, values in project.properties.items()}
    return engine_python_files(project.model_dump(mode='json'), profiles)


class ExportRequirements(unittest.TestCase):
    def test_every_supported_activity_declares_the_modules_it_loads(self):
        stdlib = set(sys.stdlib_module_names) | {'application', '__future__'}
        problems = {}
        for kind, operation in sorted(SUPPORTED):
            activity = {'id': 'a', 'name': 'A', 'type': kind, 'config': {'operation': operation} if operation else {}}
            activities = [activity] if kind == 'start' else [{'id': 's', 'name': 'S', 'type': 'start', 'config': {}}, activity]
            project = {'id': 'p', 'name': 'P', 'resources': [], 'tasks': [{
                'id': 't', 'name': 'T', 'kind': 'starter', 'groups': [], 'activities': activities,
                'transitions': [] if kind == 'start' else [{'id': 'e', 'source': 's', 'target': 'a'}]}]}
            files = engine_python_files(project, {'local': []})
            checks, _ = python_archive_requirements(project)
            declared = {module.split('.')[0] for check in checks for module in check['modules']}
            loaded = set().union(*(module_level_imports(body.decode('utf-8'))
                                   for name, body in files.items() if name.endswith('.py')))
            missing = sorted(loaded - stdlib - declared)
            if missing:
                problems[f'{kind}/{operation or "default"}'] = missing
        self.assertEqual(problems, {})


class ExportValidation(unittest.TestCase):
    def test_unsupported_activity_and_group_types_name_the_task_and_element(self):
        project = properties_project().model_dump(mode='json')
        project['tasks'][0]['activities'].insert(1, {'id': 'beam', 'name': 'Beam', 'type': 'teleport', 'config': {}})
        project['tasks'][0]['groups'] = [{'id': 'g', 'name': 'Warp', 'type': 'wormhole', 'member_activity_ids': ['beam'],
                                          'config': {}}]
        with self.assertRaises(ValueError) as raised:
            engine_python_files(project, {'dev': []})
        message = str(raised.exception)
        self.assertIn('main / Beam: activity type "teleport" is not supported by the Python engine', message)
        self.assertIn('main / group Warp: group type "wormhole" is not supported by the Python engine', message)

    def test_invalid_mapping_names_the_task_and_activity(self):
        project = properties_project().model_dump(mode='json')
        project['tasks'][0]['activities'][1]['config']['inputMappings']['broken'] = 'concat(${input.value}'
        with self.assertRaises(ValueError) as raised:
            engine_python_files(project, {'dev': []})
        self.assertIn('main / end:', str(raised.exception))


class ExportDeterminism(unittest.TestCase):
    def test_identical_input_produces_identical_files_and_archives(self):
        from app.main import build_deployment_archive
        project = properties_project()
        self.assertEqual(exported(project), exported(project))
        for archive in ('python-engine', 'zip', 'tar.gz'):
            with self.subTest(archive=archive):
                with patch('time.time', return_value=1_000_000_000.0):
                    first = build_deployment_archive(project, 'on-prem', ['dev'], None, archive, None)[0]
                with patch('time.time', return_value=1_700_000_000.0):
                    second = build_deployment_archive(project, 'on-prem', ['dev'], None, archive, None)[0]
                self.assertEqual(first, second)
                if archive == 'tar.gz':
                    with tarfile.open(fileobj=io.BytesIO(first)) as bundle:
                        self.assertTrue(all(member.mtime == 0 for member in bundle.getmembers()))
                else:
                    with zipfile.ZipFile(io.BytesIO(first)) as bundle:
                        self.assertTrue(bundle.namelist())
                        self.assertTrue(all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in bundle.infolist()))


class ExportDeploymentValues(unittest.TestCase):
    def run_cli(self, files, *args, env=None, payload='{"value": "v"}'):
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith(('PYTHON', 'MINA_'))}
        environment.update(env or {})
        with tempfile.TemporaryDirectory() as directory:
            write_files(directory, files)
            return subprocess.run([sys.executable, '-E', 'run.py', *args, '--input', payload], cwd=directory,
                                  capture_output=True, text=True, timeout=120, env=environment)

    def test_property_and_secret_overrides_resolve_like_studio_properties(self):
        project = properties_project()
        files = exported(project)
        completed = self.run_cli(files, '--task', 'main', env={
            'MINA_PROP_app.limit': '7', 'MINA_SECRET_VALUES': json.dumps({'app.region': 'apac'})})
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        output = json.loads(completed.stdout.strip().splitlines()[-1])
        # Studio Run with the same effective profile values.
        project.properties['dev'] = [EnvironmentProperty(key='app.limit', value=7, data_type='integer'),
                                     EnvironmentProperty(key='app.region', value='apac')]
        studio = asyncio.run(run_path(project, 'main', {'value': 'v'}))
        self.assertEqual(output, studio['output'])
        self.assertEqual(output, {'limit': 7, 'region': 'apac', 'value': 'v'})

    def test_invalid_typed_override_is_reported_for_the_property(self):
        completed = self.run_cli(exported(properties_project()), '--task', 'main', env={'MINA_PROP_app.limit': 'seven'})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('Invalid integer override for property app.limit', completed.stderr)
        self.assertNotIn('seven', completed.stderr)

    def test_check_and_qualification_report_on_the_packaged_task(self):
        files = exported(properties_project())
        check = self.run_cli(files, '--check')
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])
        self.assertTrue(json.loads(check.stdout)['ready'])
        qualification = self.run_cli(files, '--qualify-task', 'main', '--iterations', '20', '--concurrency', '4')
        self.assertEqual(qualification.returncode, 0, qualification.stderr[-2000:])
        report = json.loads(qualification.stdout[qualification.stdout.index('{'):])
        self.assertEqual((report['passed'], report['iterations'], report['failures']), (True, 20, 0))


class PerStepPerformanceGuards(unittest.TestCase):
    def test_activity_records_snapshot_a_pass_through_payload_once(self):
        payload = {'rows': [{'id': index, 'tags': [index]} for index in range(3)]}
        payload['alias'] = payload['rows'][0]
        context = {'context': {'taskId': 't'}}
        WorkflowRuntime.record_activity_output(Activity(id='a', type='basic', name='A'), payload, context, payload)
        record = context['activities']['a']
        self.assertIs(record['input'], record['output'])
        self.assertIsNot(record['output'], payload)
        self.assertIs(record['output']['alias'], record['output']['rows'][0])
        payload['rows'][0]['id'] = 99
        self.assertEqual(record['output']['rows'][0]['id'], 0)

    def test_snapshot_matches_deepcopy_for_cycles_and_custom_objects(self):
        import copy
        from decimal import Decimal

        class Box:
            def __init__(self, value): self.value = value

        cyclic = {'n': Decimal('1.5'), 'box': Box([1])}
        cyclic['self'] = cyclic
        copied = snapshot_value(cyclic)
        self.assertIs(copied['self'], copied)
        self.assertIsNot(copied['box'], cyclic['box'])
        self.assertEqual(copied['box'].value, [1])
        self.assertEqual(snapshot_value([(1, [2])]), copy.deepcopy([(1, [2])]))

    def test_debug_stepping_is_linear_in_task_size(self):
        def chain_project(size):
            activities = [Activity(id='start', type='start', name='start')]
            activities += [Activity(id=f'a{i}', type='basic', name=f'a{i}', config={'operation': 'empty'}) for i in range(size)]
            activities.append(Activity(id='end', type='end', name='end'))
            ids = [item.id for item in activities]
            return Project(id='perf', name='Perf', tasks=[dict(
                id='main', name='Main', kind='starter', activities=activities,
                transitions=[Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])])])

        def measure(size):
            project = chain_project(size)
            manager = DebugManager(WorkflowRuntime())

            async def drive():
                session = manager.start(project, 'main', {'id': 1}, {}, {}, [], pause_on_error=False, capture_trace=False)
                started = time.perf_counter()
                view = await manager.action(session['sessionId'], 'continue')
                self.assertEqual(view['status'], 'completed')
                return time.perf_counter() - started
            return min(asyncio.run(drive()) for _ in range(2))

        small, large = measure(300), measure(1500)
        # Linear growth is ~5x; the former per-step scans made it ~25x.
        self.assertLess(large / small, 12, (small, large))


if __name__ == '__main__':
    unittest.main()
