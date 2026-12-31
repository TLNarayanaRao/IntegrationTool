"""An Integration Library brings the project files that its tasks and connections name."""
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
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient

from app import integration_libraries as libraries, main, store
from app.models import Project
from app.runtime import WorkflowRuntime

encode = lambda text: base64.b64encode(text.encode()).decode()


def author(path='project:/Files/Templates/a.txt', files=None, **project):
    steps = [{'id': 's', 'name': 'Start', 'type': 'start'},
             {'id': 'Read', 'name': 'Read', 'type': 'file', 'config': {'operation': 'read', 'path': path}},
             {'id': 'e', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {'text': '${Read}'}}}]
    return Project.model_validate({'id': 'author', 'name': 'Author', **project,
        'files': files or [{'folder': 'Files/Templates', 'name': 'a.txt', 'content': encode('from the library')},
                           {'folder': 'Files', 'name': 'unused.txt', 'content': encode('stays here')}],
        'tasks': [{'id': 'read', 'name': 'Read', 'kind': 'subtask', 'activities': steps,
                   'transitions': [{'id': '1', 'source': 's', 'target': 'Read'}, {'id': '2', 'source': 'Read', 'target': 'e'}]}]})


def publish(project, version='1.0.0', identity='texts'):
    return libraries.publish(project, identity, 'Texts', version, '', {'tasks': ['read']})


def consumer(release, alias='texts', **more):
    task = libraries.asset_id(alias, 'read')
    steps = [{'id': 's', 'name': 'Start', 'type': 'start'}, {'id': 'Call', 'name': 'Call', 'type': 'call_task', 'config': {'operation': 'call', 'taskId': task}},
             {'id': 'e', 'name': 'End', 'type': 'end', 'config': {'inputMappings': {'text': '${Call}'}}}]
    return Project.model_validate({'id': 'consumer', 'name': 'Consumer',
        # The same path as in the library: each must read its own.
        'files': [{'folder': 'Files/Templates', 'name': 'a.txt', 'content': encode('from the project')}],
        'libraries': [{'alias': alias, 'library': release.model_dump(mode='json'), 'sha256': libraries.digest(release)}],
        'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': steps,
                   'transitions': [{'id': '1', 'source': 's', 'target': 'Call'}, {'id': '2', 'source': 'Call', 'target': 'e'}]}], **more})


def run(project):
    result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {}, {item.id: item for item in project.resources},
                                               {item.key: item.value for item in project.properties['local']}, project=project))
    return result.status, json.dumps(result.output) + ('' if result.status == 'completed' else str(result.logs[-3:]))


class LibraryFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.addCleanup(patch.stopall)
        patch.object(store, 'PROJECTS_DIR', self.root / 'projects').start()
        patch.object(libraries, 'catalog_location', return_value=self.root / 'catalog').start()

    def test_only_named_files_are_published(self):
        self.assertEqual([item.name for item in publish(author()).files], ['a.txt'])
        self.assertEqual([item.name for item in publish(author('project:/files/TEMPLATES/a.txt')).files], ['a.txt'])
        self.assertEqual([item.name for item in publish(author('project:/Files/${properties.name}')).files], ['a.txt', 'unused.txt'])
        self.assertEqual([item.name for item in publish(author("concat('project:/Files/unused.txt', '')")).files], ['unused.txt'])
        self.assertNotIn('files', publish(author('C:/data/in.txt')).model_dump())  # the checksum of existing libraries stays

    def test_a_missing_file_or_a_private_key_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'no file Files/gone.txt'):
            publish(author('project:/Files/gone.txt'))
        for name, content in (('tls.pem', '-----BEGIN PRIVATE KEY-----'), ('store.p12', 'x')):
            with self.assertRaisesRegex(ValueError, 'private key'):
                publish(author(f'project:/Files/{name}', [{'folder': 'Files', 'name': name, 'content': encode(content)}]))

    def test_the_library_reads_its_own_file(self):
        status, output = run(consumer(publish(author())))
        self.assertEqual(status, 'completed')
        self.assertIn('from the library', output)

    def test_a_path_in_a_property_default(self):
        project = author('${properties.template}', properties={'local': [{'key': 'template', 'value': 'project:/Files/Templates/a.txt', 'data_type': 'string'}]})
        using = consumer(publish(project))
        self.assertIn('from the library', run(using)[1])
        defaults = libraries.studio_project(using)['libraries'][0]['profile_defaults']
        self.assertEqual(defaults[0]['value'], 'project:/Libraries/texts/Files/Templates/a.txt')

    def test_library_files_are_not_shown_or_stored_as_project_files(self):
        project = consumer(publish(author()))
        self.assertEqual(len(project.files), 2)
        self.assertEqual([item['folder'] for item in libraries.studio_project(project)['files']], ['Files/Templates'])
        store.save_project(project)
        saved = json.loads((self.root / 'projects/consumer/project.json').read_text(encoding='utf-8'))
        self.assertEqual([item['folder'] for item in saved['files']], ['Files/Templates'])
        self.assertIn('from the library', run(store.get_project('consumer'))[1])
        self.assertEqual(len(Project.model_validate(project.model_dump()).files), 2)  # once, not twice
        self.assertEqual(len(libraries.pinned_project(project, []).files), 1)

    def test_a_library_that_uses_a_library_brings_both_files(self):
        inner = publish(author())
        middle = consumer(inner)
        middle.tasks[0].kind, middle.tasks[0].id = 'subtask', 'read'
        outer = libraries.publish(middle, 'outer', 'Outer', '1.0.0', '', {'tasks': ['read']})
        self.assertEqual([item.folder for item in outer.files], ['Libraries/texts/Files/Templates'])
        self.assertIn('from the library', run(consumer(outer, 'outer'))[1])

    def test_the_archive_and_the_python_export_carry_the_file(self):
        release = publish(author())
        self.assertEqual(libraries.save_release(release), release)
        self.assertEqual(libraries.catalog_release('texts', '1.0.0').files, release.files)
        project = consumer(release)
        from app.raw_python import engine_python_files
        files = engine_python_files(project.model_dump(), {'local': []})
        folder = self.root / 'export'
        for name, data in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
        script = ("import asyncio\nfrom application.tasks.task_0_main import run\n"
                  "result = asyncio.run(run({}))\nassert result.status == 'completed', result.logs\nprint(result.output)")
        done = subprocess.run([sys.executable, '-E', '-c', script], cwd=folder, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('from the library', done.stdout)

    def test_the_exported_connection_check_reads_a_certificate_of_the_project(self):
        steps = [{'id': 's', 'name': 'Start', 'type': 'start'}, {'id': 'Call', 'name': 'Call', 'type': 'http', 'config': {'resourceId': 'api', 'method': 'GET', 'url': '/'}},
                 {'id': 'gone', 'name': 'Gone', 'type': 'http', 'config': {'resourceId': 'gone', 'method': 'GET', 'url': '/'}}]
        project = Project.model_validate({'id': 'tls', 'name': 'Tls', 'files': [{'folder': 'Files', 'name': 'ca.pem', 'content': encode('a certificate')}],
            'properties': {'local': [{'key': 'ca', 'value': 'project:/Files/ca.pem', 'data_type': 'string'}]},
            'resources': [{'id': 'api', 'type': 'http', 'name': 'Api', 'config': {'baseUrl': 'https://localhost:9', 'caFile': '${properties.ca}'}},
                          {'id': 'gone', 'type': 'http', 'name': 'Gone', 'config': {'baseUrl': 'https://localhost:9', 'caFile': 'project:/Files/gone.pem'}}],
            'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': steps,
                       'transitions': [{'id': '1', 'source': 's', 'target': 'Call'}, {'id': '2', 'source': 'Call', 'target': 'gone'}]}]})
        from app.raw_python import engine_python_files
        folder = self.root / 'export'
        for name, data in engine_python_files(project.model_dump(), {'local': []}).items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
        script = ("import json\nfrom pathlib import Path\nfrom application.connection_probe import check_connections\nfrom application.engine.models import Project\n"
                  f"project = Project.model_validate_json({project.model_dump_json()!r})\nseen = []\n"
                  "def prober(target, timeout, ca_file=None, verify=True):\n    seen.append(Path(ca_file).read_text())\n    return {'status': 'reachable'}\n"
                  "report = check_connections(project, {'ca': 'project:/Files/ca.pem'}, lambda task: None, prober=prober)\n"
                  "print(json.dumps([seen, {row['name']: [row['status'], row.get('message', '')] for row in report['connections']}]))")
        done = subprocess.run([sys.executable, '-E', '-c', script], cwd=folder, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        seen, rows = json.loads(done.stdout)
        self.assertEqual(seen, ['a certificate'])
        self.assertEqual(rows['Api'][0], 'reachable')
        self.assertEqual(rows['Gone'][0], 'unreachable')
        self.assertIn('no file Files/gone.pem', rows['Gone'][1])

    def test_a_connection_test_finds_the_file_of_the_library(self):
        key = author(files=[{'folder': 'Files', 'name': 'ca.pem', 'content': encode('a certificate')}], resources=[
            {'id': 'mail', 'type': 'smtp', 'name': 'Mail', 'config': {'host': 'localhost', 'caFile': 'project:/Files/ca.pem'}}])
        release = libraries.save_release(libraries.publish(key, 'mail', 'Mail', '1.0.0', '', {'resources': ['mail']}))
        shown = next(item for item in libraries.studio_project(consumer(release, 'mail', tasks=[]))['resources'])
        seen = {}
        with patch('app.email_connectors.check_connection', side_effect=lambda _kind, cfg: seen.update(cfg) or {'ok': True, 'message': ''}), TestClient(main.app) as client:
            answer = client.post('/api/connections/test', json=shown).json()
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(Path(seen['caFile']).name, 'ca.pem')


if __name__ == '__main__':
    unittest.main()
