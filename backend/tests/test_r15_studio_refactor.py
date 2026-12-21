"""Round 15 · Studio Rename and Update References keeps behaviour identical.

frontend/src/studioRefactor.ts renames an environment property or a task
variable and rewrites every reference. frontend/tests/r15-studio-refactor.test.mjs
applies those renames to sample projects and stores each result as a patch of
changed string values in fixtures/r15_studio_refactor_cases.json (it fails if
the fixture is stale). Here every original sample and its renamed copy run
through the Studio runtime (the Run path), each in its own folder, and the
observations -- status, output, every activity output, called tasks, logged
failures, the escaped fault and the files written -- must be identical once the
new name is read back as the old one.
"""
from __future__ import annotations

import asyncio
import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

from app.models import Project
from app.runtime import WorkflowRuntime

try:
    from backend.tests import test_execution_parity_matrix as parity
except ImportError:  # Run from backend/tests directly.
    import test_execution_parity_matrix as parity

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'r15_studio_refactor_cases.json'


def apply_patch(data, patch, drop_process=False):
    result = copy.deepcopy(data)
    if drop_process:  # Studio drops the legacy copy of a task after a task edit.
        result.pop('process', None)
    for path, before, after in patch:
        parent = result
        for key in path[:-1]:
            parent = parent[key]
        assert parent[path[-1]] == before, (path, parent[path[-1]], before)
        parent[path[-1]] = after
    return result


def read_back(value, old, new):
    """The renamed run may echo the new name (an Assign output carries the variable name)."""
    pattern = re.compile(r'(?<![\w.-])' + re.escape(new) + r'(?![\w-])')
    if isinstance(value, dict):
        return {read_back(key, old, new): read_back(item, old, new) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(read_back(item, old, new) for item in value)
    if isinstance(value, str):
        return pattern.sub(old, value)
    return value


class StudioRenameKeepsBehaviour(unittest.TestCase):
    maxDiff = None

    def run_project(self, name, data, folder: Path):
        project = Project.model_validate(data)
        server_tasks = parity.SAMPLE_SERVER_TASKS.get(name, set())
        cases = [item.id for item in project.tasks if not item.library_origin and item.id not in server_tasks]

        async def run_all():
            runtime = WorkflowRuntime()
            results = [await asyncio.wait_for(parity.run_path(runtime, project, task_id, {}, folder), 120) for task_id in cases]
            await runtime.drain_background()
            return results

        with parity.isolated(folder):
            observed = asyncio.run(run_all())
        return dict(zip(cases, observed)), parity.side_effects(folder)

    def test_fixture_is_generated_by_the_studio_refactoring_module(self):
        cases = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.assertGreaterEqual(len(cases), 8)
        self.assertGreaterEqual(len({case['sample'] for case in cases}), 6)
        self.assertEqual({case['rename']['kind'] for case in cases}, {'property', 'variable'})
        for case in cases:
            data = json.loads((parity.SAMPLES / f"{case['sample']}.json").read_text(encoding='utf-8'))
            renamed = apply_patch(data, case['patch'], case.get('drop_process', False))  # every 'before' matches the current sample
            Project.model_validate(renamed)
            rename = case['rename']
            if rename['kind'] == 'variable':
                task = next(item for item in renamed['tasks'] if item['id'] == rename['taskId'])
                self.assertIn(rename['to'], [item['name'] for item in task['task_variables']])
                self.assertNotIn('${vars.' + rename['from'] + '}', json.dumps(task))
            else:
                for values in renamed['properties'].values():
                    keys = [item['key'] for item in values]
                    self.assertNotIn(rename['from'], keys)

    def test_the_comparison_catches_a_rename_that_misses_a_reference(self):
        case = next(item for item in json.loads(FIXTURE.read_text(encoding='utf-8'))
                    if item['rename'].get('from') == 'ordersCsv')
        data = json.loads((parity.SAMPLES / f"{case['sample']}.json").read_text(encoding='utf-8'))
        declaration_only = [entry for entry in case['patch'] if '${vars.' not in entry[1]]
        self.assertLess(len(declaration_only), len(case['patch']))
        with tempfile.TemporaryDirectory() as root:
            original = self.run_project(case['sample'], data, Path(root) / 'original')
            broken = self.run_project(case['sample'], apply_patch(data, declaration_only), Path(root) / 'broken')
        self.assertNotEqual(read_back(broken, 'ordersCsv', 'orderLines')[0], original[0])

    def test_renamed_samples_run_exactly_like_the_originals(self):
        cases = json.loads(FIXTURE.read_text(encoding='utf-8'))
        try:
            for case in cases:
                name, rename = case['sample'], case['rename']
                parity._extra_volatile = parity.SAMPLE_VOLATILE.get(name, set())
                parity._volatile_files = parity.SAMPLE_VOLATILE_FILES.get(name, ())
                data = json.loads((parity.SAMPLES / f'{name}.json').read_text(encoding='utf-8'))
                with tempfile.TemporaryDirectory() as root:
                    original = self.run_project(name, data, Path(root) / 'original')
                    renamed = self.run_project(name, apply_patch(data, case['patch'], case.get('drop_process', False)), Path(root) / 'renamed')
                renamed = read_back(renamed, rename['from'], rename['to'])
                with self.subTest(sample=name, rename=rename['from']):
                    self.assertTrue(original[0], name)
                    self.assertEqual(renamed[0], original[0], f'{name}: renaming {rename["from"]} changed a run result')
                    self.assertEqual(renamed[1], original[1], f'{name}: renaming {rename["from"]} changed the files written')
        finally:
            parity._extra_volatile, parity._volatile_files = set(), ()


if __name__ == '__main__':
    unittest.main()
