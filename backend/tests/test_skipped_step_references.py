"""References to a step that a branch skipped are empty, however Studio spells them."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime

TEXT = {'type': 'object', 'properties': {'value': {'type': 'string'}}}
CASES = {
    'first': ('coalesce(${Skipped.value}, ${Taken.value})', 't'),
    'whole': ('coalesce(${Skipped}, ${Taken.value})', 't'),
    'exists': ('exists(${Skipped.value})', False),
    'joined': ('concat("a", ${Skipped.value})', 'a'),
    'long': ('coalesce(${activities.Skipped.output.value}, ${Taken.value})', 't'),
    'literal': ('concat("a", "${NOT_A_STEP}")', 'a${NOT_A_STEP}'),
}


def project():
    step = lambda name: {'id': name, 'name': name, 'type': 'mapper', 'config': {
        'operation': 'map', 'targetSchema': TEXT, 'mappings': [{'target': 'value', 'source': f'"{name[0].lower()}"'}]}}
    return {'id': 'branches', 'name': 'Branches', 'schemas': [], 'resources': [], 'tasks': [{
        'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [], 'activities': [
            {'id': 'Start', 'name': 'Start', 'type': 'start', 'config': {}}, step('Skipped'), step('Taken'),
            {'id': 'End', 'name': 'End', 'type': 'end', 'config': {
                'inputMappings': {f'result.{key}': source for key, (source, _) in CASES.items()}}}],
        'transitions': [
            {'id': '1', 'source': 'Start', 'target': 'Skipped', 'type': 'success_condition', 'condition': '${input.go} == true'},
            {'id': '2', 'source': 'Start', 'target': 'Taken', 'type': 'success_no_match'},
            {'id': '3', 'source': 'Skipped', 'target': 'End'}, {'id': '4', 'source': 'Taken', 'target': 'End'}]}]}


class SkippedStepReferences(unittest.TestCase):
    expected = {key: value for key, (_, value) in CASES.items()}

    def test_run(self):
        model = Project.model_validate(project())
        result = asyncio.run(WorkflowRuntime().run(model.tasks[0], {'go': False}, {}, {}, project=model, environment='local'))
        self.assertEqual((result.status, result.output), ('completed', self.expected))

    def test_exported_python(self):
        files = engine_python_files(Project.model_validate(project()).model_dump(mode='json'), {'dev': []})
        with tempfile.TemporaryDirectory() as directory:
            for name, content in files.items():
                path = Path(directory, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            command = ('import asyncio,json,sys;sys.path.insert(0,sys.argv[1]);from application.main import run_task;'
                       'print("RESULT"+json.dumps(asyncio.run(run_task("main", {"go": False}, "dev"))))')
            done = subprocess.run([sys.executable, '-c', command, directory], cwd=directory,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout.split('RESULT')[1]), self.expected)

if __name__ == '__main__':
    unittest.main()