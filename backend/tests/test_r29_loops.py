import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.models import Project
from app.mypyunit import activity_names, check_case, run_case, validate_suite

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / 'frontend' / 'public' / 'samples'


def activity(name, kind='log', **config):
    return {'id': name, 'name': name, 'type': kind, 'config': config, 'position': {'x': 0, 'y': 0}}


def flow(names, groups, extra=()):
    steps = [activity('Start', 'start'), *[activity(name, message=name) for name in names], activity('End', 'end')]
    order = ['Start', *names, 'End']
    return Project.model_validate({
        'id': 'loops', 'name': 'loops', 'tasks': [{
            'id': 'main', 'name': 'Main', 'kind': 'subtask', 'activities': steps,
            'transitions': [{'id': f'{a}-{b}', 'source': a, 'target': b, 'type': 'success'} for a, b in zip(order, order[1:])] + list(extra),
            'groups': groups}]})


def group(name, kind, members, parent=None, **config):
    return {'id': name, 'name': name, 'type': kind, 'config': config, 'member_activity_ids': members, 'parent_group_id': parent}


def counts(project, mode):
    seen = asyncio.run(run_case(project, {'name': 'case', 'task': 'main', 'input': {}}, 'local', {}, mode, 10))
    return seen['status'], {row['activity']: row['times'] for row in seen['coverage']}


class NestedRouteTests(unittest.TestCase):
    def test_a_parallel_loop_may_end_another_parallel_loop(self):
        project = flow(['A', 'B'], [group('Outer', 'parallel_for_each', ['A'], source=[1, 2]),
                                    group('Inner', 'parallel_for_each', ['B'], 'Outer', source=[1, 2, 3])])
        for mode in ('Run', 'Debug'):
            with self.subTest(mode):
                status, seen = counts(project, mode)
                self.assertEqual((status, seen['A'], seen['B'], seen['End']), ('completed', 2, 6, 1))

    def test_a_scope_that_continues_after_a_fault_may_end_a_parallel_loop(self):
        project = flow(['A', 'B'], [group('Outer', 'parallel_for_each', ['A'], source=[1, 2]),
                                    group('Safe', 'scope', ['B'], 'Outer', faultHandlers=[{'action': 'continue'}])])
        for mode in ('Run', 'Debug'):
            with self.subTest(mode):
                status, seen = counts(project, mode)
                self.assertEqual((status, seen['A'], seen['B'], seen['End']), ('completed', 2, 2, 1))


class BackgroundLoopTests(unittest.TestCase):
    def test_testing_a_background_loop_ends(self):
        # In its own process: the fault was a loop that never gave control back, which no timeout can stop.
        code = ("import asyncio, json, sys; sys.path.insert(0, 'backend'); from app.models import Project; from app.mypyunit import run_case; "
                "p = Project.model_validate(json.load(open('frontend/public/samples/group-operations.json', encoding='utf-8'))); "
                "t = next(t for t in p.tasks if t.name == 'Background-Scope'); "
                "print([asyncio.run(run_case(p, {'name': 'x', 'task': t.id, 'input': {}}, 'local', {}, m, 10))['status'] for m in ('Run', 'Debug') * 3])")
        done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60, env=dict(os.environ))
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        self.assertEqual(done.stdout.count('completed'), 6)


class SampleSuiteTests(unittest.TestCase):
    def test_every_suite_in_a_sample_project_passes(self):
        async def check():
            found = 0
            for path in sorted(SAMPLES.glob('*.json')):
                content = json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(content, dict) or not content.get('test_suites'):
                    continue
                project = Project.model_validate(content)
                environment = project.active_environment or 'local'
                properties = {item.key: item.value for item in project.properties.get(environment, [])}
                for name, suite in project.test_suites.items():
                    for case in validate_suite(project, suite):
                        for mode in ('Run', 'Debug'):
                            found += 1
                            with self.subTest(sample=path.stem, suite=name, case=case.get('name'), mode=mode):
                                seen = check_case(case, await run_case(project, case, environment, properties, mode, 30), activity_names(project))
                                self.assertTrue(seen['passed'], seen['errors'])
            return found
        self.assertGreater(asyncio.run(check()), 20)


class ProjectFolderSuiteTests(unittest.TestCase):
    """The pipeline reads the suites of a project folder from its tests files."""

    def read(self, descriptor, files):
        sys.path.insert(0, str(ROOT / 'scripts' / 'ci'))
        self.addCleanup(sys.path.remove, str(ROOT / 'scripts' / 'ci'))
        from project_source import read_project
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'tests').mkdir()
            for name, value in {'project.json': descriptor, 'packaging.json': {}, **files}.items():
                (folder / name).write_text(json.dumps(value), encoding='utf-8')
            return read_project(folder)

    def test_suites_are_read_from_the_tests_folder(self):
        layout = {'version': 1, 'tasks': [], 'packaging': 'packaging.json', 'tests': ['tests/Smoke.test.json']}
        project = self.read({'id': 'p', 'layout': layout}, {'tests/Smoke.test.json': {'name': 'Smoke tests', 'suite': {'cases': []}}})
        self.assertEqual(project['test_suites'], {'Smoke tests': {'cases': []}})

    def test_an_older_folder_keeps_the_suites_of_project_json(self):
        layout = {'version': 1, 'tasks': [], 'packaging': 'packaging.json'}
        project = self.read({'id': 'p', 'layout': layout, 'test_suites': {'Old': {'cases': []}}}, {})
        self.assertEqual(project['test_suites'], {'Old': {'cases': []}})


if __name__ == '__main__':
    unittest.main()