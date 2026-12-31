"""Resources > Files: stored with the project, usable in Run, a package, the Python export and CI."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from pydantic import ValidationError

from app import project_files
from app.models import Activity, Project
from app.runtime import WorkflowRuntime

BINARY = bytes(range(256)) * 3
TEXT = 'Grüße, 😀\nline two\n'
encode = lambda raw: base64.b64encode(raw).decode()


def project(path='project:/Files/Templates/hello.txt', **config):
    return {
        'id': 'files-demo', 'name': 'Files demo', 'file_folders': ['Files/Empty', 'Certificates'],
        'files': [{'folder': 'Files/Templates', 'name': 'hello.txt', 'content': encode(TEXT.encode())},
                  {'folder': 'Certificates/Test', 'name': 'data ü.bin', 'content': encode(BINARY)}],
        'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
            {'id': 'Start', 'name': 'Start', 'type': 'start'},
            {'id': 'Read', 'name': 'Read', 'type': 'file', 'config': {'operation': 'read', 'path': path, **config}},
            {'id': 'End', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {'result': '${Read}'}}}],
            'transitions': [{'id': 'a', 'source': 'Start', 'target': 'Read'}, {'id': 'b', 'source': 'Read', 'target': 'End'}]}],
    }


def run(data):
    model = Project.model_validate(data)
    return asyncio.run(WorkflowRuntime().run(model.tasks[0], {}, {item.id: item for item in model.resources}, {}, project=model))


class ProjectFilesTest(unittest.TestCase):
    def test_activity_reads_a_project_file(self):
        for path in ('project:/Files/Templates/hello.txt', 'project:/files/templates/HELLO.txt'):
            result = run(project(path))
            self.assertEqual(result.status, 'completed', result.logs)
            self.assertIn('Grüße, 😀', json.dumps(result.output, ensure_ascii=False))

    def test_mapped_path_and_property_in_path(self):
        data = project('', inputMappings={'path': 'project:/Files/Templates/hello.txt'})
        self.assertIn('line two', json.dumps(run(data).output))
        runtime, model = WorkflowRuntime(), Project.model_validate(project())
        path = runtime.resolve('project:/Files/${properties.kind}/hello.txt', {'properties': {'kind': 'Templates'}, 'project': model})
        self.assertEqual(Path(path).read_bytes(), TEXT.encode())

    def test_a_property_can_name_the_file(self):
        properties = {'template': 'project:/Files/Templates/hello.txt', 'folder': 'project:/Files/Templates', 'gone': 'project:/Files/gone.txt'}
        def run_with(data):
            model = Project.model_validate(data)
            return asyncio.run(WorkflowRuntime().run(model.tasks[0], {}, {}, properties, project=model))
        for path in ('${properties.template}', '${properties.folder}/hello.txt'):
            result = run_with(project(path))
            self.assertIn('line two', json.dumps(result.output), result.logs)
        result = run_with(project('', inputMappings={'path': '${properties.template}'}))
        self.assertIn('line two', json.dumps(result.output), result.logs)
        self.assertIn('no file Files/gone.txt', str(run_with(project('${properties.gone}')).logs))
        self.assertIn('read-only', str(run_with(project('${properties.template}', operation='delete')).logs))
        # Data that only looks like a path stays data.
        self.assertEqual(run_with(project('project:/Files/Templates/hello.txt')).status, 'completed')
        runtime, model = WorkflowRuntime(), Project.model_validate(project())
        context = {'properties': properties, 'project': model, 'last': properties['template'], 'input': properties['template']}
        self.assertEqual(runtime.resolve('${last}', context), properties['template'])

    def test_missing_file_is_named(self):
        result = run(project('project:/Files/Nope.txt'))
        self.assertEqual(result.status, 'failed')
        self.assertIn('has no file Files/Nope.txt', json.dumps(result.logs))

    def test_incoming_data_cannot_select_a_file(self):
        model = Project.model_validate(project('', inputMappings={'path': '${input.path}'}))
        result = asyncio.run(WorkflowRuntime().run(model.tasks[0], {'path': 'project:/Files/Templates/hello.txt'}, {}, {}, project=model))
        self.assertEqual(result.status, 'failed')

    def test_project_files_are_read_only(self):
        for operation in ('write', 'delete', 'rename'):
            data = project(operation=operation)
            result = run(data)
            self.assertEqual(result.status, 'failed', operation)
            self.assertIn('read-only', json.dumps(result.logs), operation)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'copy.bin'
            result = run(project('project:/Certificates/Test/data ü.bin', operation='copy', destination=str(target)))
            self.assertEqual(result.status, 'completed', result.logs)
            self.assertEqual(target.read_bytes(), BINARY)

    def test_changed_or_removed_copy_is_restored(self):
        item = Project.model_validate(project()).files[1]
        path = Path(project_files.local_path(item))
        self.assertEqual(path.read_bytes(), BINARY)
        os.chmod(path, 0o600)
        path.write_bytes(b'broken')
        self.assertEqual(Path(project_files.local_path(item)).read_bytes(), BINARY)
        os.chmod(path, 0o600)
        path.unlink()
        self.assertEqual(Path(project_files.local_path(item)).read_bytes(), BINARY)

    def test_invalid_files_are_refused(self):
        good = {'folder': 'Files', 'name': 'a.txt', 'content': ''}
        bad = [{'folder': 'Connections'}, {'folder': '../x'}, {'folder': 'Files//x'}, {'folder': 'Files/CON'}, {'name': '../a'},
               {'name': 'a/b'}, {'name': 'nul.txt'}, {'name': 'a.'}, {'name': ''}, {'content': 'not base64'}, {'content': 'YQ='}]
        for change in bad:
            with self.subTest(change), self.assertRaises(ValidationError):
                Project.model_validate({'id': 'x', 'name': 'x', 'files': [{**good, **change}]})
        for files, folders in (([good, {**good, 'name': 'A.TXT'}], []), ([{**good, 'name': 'Sub'}], ['Files/Sub'])):
            with self.assertRaises(ValidationError):
                Project.model_validate({'id': 'x', 'name': 'x', 'files': files, 'file_folders': folders})
        with patch.object(project_files, 'MAX_PROJECT_FILE_BYTES', 3), self.assertRaises(ValidationError):
            Project.model_validate({'id': 'x', 'name': 'x', 'files': [{**good, 'content': encode(b'1234')}]})

    def test_projects_without_files_are_stored_as_before(self):
        saved = Project.model_validate({'id': 'x', 'name': 'x'}).model_dump()
        self.assertNotIn('files', saved)
        self.assertNotIn('file_folders', saved)

    def test_python_export_runs_with_its_files(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'MINA_DATA_DIR': folder}):
            from app.main import build_deployment_archive
            raw, *_ = build_deployment_archive(Project.model_validate(project('project:/Certificates/Test/data ü.bin', readAs='Binary')),
                                               'on-prem', ['local'], None, 'python-engine', None)
            package = Path(folder) / 'app.pyz'
            package.write_bytes(raw)
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                stored = [name for name in archive.namelist() if name.startswith('project_files/0')]
                self.assertEqual([archive.read(name) for name in stored], [TEXT.encode(), BINARY])
                archive.extractall(Path(folder) / 'app')
            code = ("import asyncio, sys; sys.path.insert(0, sys.argv[1]); from application.project import build_project; "
                    "from application.engine.project_files import resolve_file; "
                    "p = build_project(); print(open(resolve_file('project:/Certificates/Test/data \\u00fc.bin', p), 'rb').read() == bytes(range(256)) * 3)")
            for source in (Path(folder) / 'app', package):
                done = subprocess.run([sys.executable, '-c', code, str(source)], capture_output=True, text=True, timeout=120)
                self.assertEqual(done.stdout.strip(), 'True', done.stderr)

    def test_packages_and_ci_keep_the_files(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'MINA_DATA_DIR': folder}):
            from app.main import build_deployment_archive
            data = project()
            raw, *_ = build_deployment_archive(Project.model_validate(data), 'on-prem', ['local'], None, 'mpkg', None)
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                packaged = json.loads(archive.read('application/project.json'))
            self.assertEqual(packaged['files'], data['files'])
            self.assertEqual(packaged['file_folders'], data['file_folders'])

            root = Path(folder) / 'source'
            for item in data['files']:
                target = root / 'resources' / item['folder'] / item['name']
                target.parent.mkdir(parents=True)
                target.write_bytes(base64.b64decode(item['content']))
            for name, value in (('tasks/main.json', data['tasks'][0]), ('packaging/packaging.json', {})):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(json.dumps(value), encoding='utf-8')
            (root / 'project.json').write_text(json.dumps({'id': 'files-demo', 'name': 'Files demo', 'layout': {
                'version': 1, 'tasks': ['tasks/main.json'], 'packaging': 'packaging/packaging.json',
                'files': [f"resources/{item['folder']}/{item['name']}" for item in data['files']]}}), encoding='utf-8')
            sys.path.insert(0, str(Path(__file__).parents[2] / 'scripts' / 'ci'))
            try:
                from project_source import read_project
            finally:
                sys.path.pop(0)
            self.assertEqual(read_project(root)['files'], data['files'])

    def test_version_history_keeps_each_file_once(self):
        from app import project_versions, store
        with tempfile.TemporaryDirectory() as folder, patch.object(store, 'DATA_DIR', Path(folder)), \
                patch.dict(os.environ, {'MINA_PROJECT_VERSION_LIMIT': '3', 'MINA_PROJECT_VERSION_COALESCE_SECONDS': '0'}):
            def count(table):
                with project_versions.database() as db:
                    return db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            data = project()
            first = project_versions.record('files-demo', data, now=1)
            self.assertIsNone(project_versions.record('files-demo', project(), now=2))
            changed = project()
            changed['files'][0]['content'] = encode(b'changed')
            versions = [project_versions.record('files-demo', {**changed, 'name': f'v{index}'}, now=3 + index) for index in range(2)]
            self.assertEqual(count('version_files'), 3)
            self.assertEqual(project_versions.get_version('files-demo', first['id'])['project'], data)
            self.assertEqual(project_versions.get_version('files-demo', versions[0]['id'])['project']['files'], changed['files'])
            project_versions.record('files-demo', {**changed, 'name': 'v3'}, now=9)
            self.assertIsNone(project_versions.get_version('files-demo', first['id']))
            self.assertEqual(count('version_files'), 2)
            self.assertEqual(data, project())
            project_versions.delete_project_versions('files-demo')
            self.assertEqual((count('version_files'), count('version_file_uses')), (0, 0))

    def test_connection_test_reads_the_files_it_is_sent(self):
        from app import main
        seen = {}

        def check(kind, config):
            seen.update(config, text=Path(config['caFile']).read_text(encoding='utf-8'))
            return {'ok': True}
        request = main.ConnectionTestRequest(id='m', name='Mail', type='smtp', config={'caFile': 'project:/Files/Templates/hello.txt', 'host': 'h'},
                                             project_files=project()['files'][:1])
        with patch('app.email_connectors.check_connection', check):
            self.assertEqual(asyncio.run(main.test_connection(request)), {'ok': True})
        self.assertEqual((seen['host'], seen['text']), ('h', TEXT))
        request = main.ConnectionTestRequest(id='m', name='Mail', type='smtp', config={'caFile': 'project:/Files/gone.pem'})
        answer = asyncio.run(main.test_connection(request))
        self.assertFalse(answer['ok'])
        self.assertIn('gone.pem', answer['message'])

    def test_copies_of_a_killed_process_are_removed(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(project_files.tempfile, 'gettempdir', lambda: folder):
            names = ['mina-files-111-a', 'mina-files-222-b', 'mina-files-other-c', 'mina-files-0-d']
            for name in names:
                (Path(folder) / name / 'x').mkdir(parents=True)

            def kill(pid, _signal):
                if pid == 111:
                    raise ProcessLookupError
            # Only the module sees a Linux system here; the real one keeps its own name.
            system = type('Linux', (), {'__getattr__': lambda _self, name: getattr(os, name)})()
            system.name, system.kill, system.getuid = 'posix', kill, lambda: Path(folder).lstat().st_uid
            with patch.object(project_files, 'os', system):
                project_files._remove_abandoned()
            self.assertEqual(sorted(path.name for path in Path(folder).iterdir()), sorted(names[1:]))


if __name__ == '__main__':
    unittest.main()
