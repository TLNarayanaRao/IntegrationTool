"""Python Invoke and Java Invoke code in the Engine Python export.

The archive must carry a selected single-file source, list the libraries that
code imports, follow the selected Source mode and refuse broken inline Python.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app import raw_python


def project(config, kind='python'):
    return {'id': 'p', 'name': 'P', 'resources': [], 'tasks': [{
        'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [],
        'activities': [{'id': 's', 'name': 'S', 'type': 'start', 'config': {}},
                       {'id': 'a', 'name': 'Score', 'type': kind, 'config': {'operation': 'invoke', **config}}],
        'transitions': [{'id': 'e', 'source': 's', 'target': 'a'}]}]}


def requirements(item):
    checks, external = raw_python.python_archive_requirements(item)
    return {check['name']: check for check in checks}, external


class ExportInvokeSources(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, text):
        path = self.folder / name
        path.write_text(text, encoding='utf-8')
        return str(path)

    def run_archive(self, item):
        root = self.folder / 'archive'
        for name, body in raw_python.engine_python_files(item, {'local': []}).items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        done = subprocess.run([sys.executable, '-I', str(root / 'run.py'), '--task', 'main', '--input', '{"n": 4}'],
                              capture_output=True, text=True, cwd=self.folder, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_selected_python_file_travels_inside_the_archive_and_runs_without_the_original(self):
        path = self.write('scoring.py', 'def score(data):\n    return data["n"] * 10\n')
        item = project({'mode': 'Python file / package', 'artifactPath': path, 'function': 'score'})
        self.assertEqual(requirements(item)[1], [])
        root = self.folder / 'archive'
        files = raw_python.engine_python_files(item, {'local': []})
        self.assertFalse(any(b'scoring.py' in body for name, body in files.items() if name.startswith('application/tasks/')))
        Path(path).rename(self.folder / 'moved.txt')
        for name, body in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(body)
        done = subprocess.run([sys.executable, '-I', str(root / 'run.py'), '--task', 'main', '--input', '{"n": 4}'],
                              capture_output=True, text=True, cwd=self.folder, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('40', done.stdout)
        self.assertIn('"scoring"', done.stdout)
        self.assertEqual(item['tasks'][0]['activities'][1]['config']['artifactPath'], path, 'the project itself is unchanged')

    def test_a_selected_file_wins_over_stale_inline_source(self):
        path = self.write('scoring.py', 'def score(data):\n    return "from file"\n')
        item = project({'mode': 'Python file / package', 'artifactPath': path, 'function': 'score',
                        'sourceCode': 'def score(data):\n    return "stale"\n'})
        self.assertIn('from file', json.dumps(self.run_archive(item)))

    def test_missing_packages_and_environment_paths_stay_visible_to_preflight(self):
        stale = 'def score(data):\n    return 1\n'
        for path in (str(self.folder / 'missing.py'), str(self.folder / 'lib.whl'), '${properties.module_path}'):
            item = project({'mode': 'Python file / package', 'artifactPath': path, 'function': 'score', 'sourceCode': stale})
            self.assertEqual(requirements(item)[1], [path])
        jar = str(self.folder / 'rules.jar')
        item = project({'mode': 'JAR / class', 'artifactPath': jar, 'className': 'Rules', 'method': 'run',
                        'sourceCode': 'class Rules {}'}, 'java')
        self.assertEqual(requirements(item)[1], [jar])

    def test_source_that_would_behave_differently_stays_external(self):
        for text in ('HERE = __file__\ndef score(data):\n    return 1\n', 'def score(data):\n    return "${x}"\n'):
            path = self.write('scoring.py', text)
            item = project({'artifactPath': path, 'function': 'score'})
            self.assertEqual(requirements(item)[1], [path])

    def test_a_standalone_java_source_travels_but_one_with_neighbours_does_not(self):
        path = self.write('Rules.java', 'public class Rules { public static String run(String x) { return x; } }')
        item = project({'mode': 'JAR / class', 'artifactPath': path, 'className': 'Rules', 'method': 'run'}, 'java')
        self.assertEqual(requirements(item)[1], [])
        self.write('Helper.java', 'class Helper {}')
        self.assertEqual(requirements(item)[1], [path])

    def test_libraries_imported_by_inline_python_are_required(self):
        checks, _ = requirements(project({'function': 'score', 'sourceCode': (
            'import json, pandas\nfrom yaml import safe_load\ntry:\n    import orjson\nexcept ImportError:\n    orjson = None\n'
            'def score(data):\n    import requests\n    return data\ndef unused():\n    import torch\n')}))
        names = {name.removeprefix('Python Invoke import ') for name in checks if name.startswith('Python Invoke import ')}
        self.assertEqual(names, {'pandas', 'yaml', 'requests'})
        self.assertTrue(checks['Python Invoke import yaml']['install'].endswith('PyYAML'))

    def test_broken_inline_python_is_refused_with_its_location(self):
        with self.assertRaisesRegex(ValueError, r'Main / Score: inline Python has a syntax error on line 2'):
            raw_python.engine_python_files(project({'function': 'score', 'sourceCode': 'x = 1\ndef score(data) return data\n'}),
                                           {'local': []})


if __name__ == '__main__':
    unittest.main()
