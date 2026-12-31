"""Text holding half of a character (a cut emoji) gets an answer that says so, never an internal server error."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import store

HALF = '\ud83d'
JSON_BODY = {'content-type': 'application/json'}


def _project(text, project_id='orders'):
    return {'id': project_id, 'name': 'Orders', 'tasks': [{'id': 'main', 'name': 'Main', 'activities': [
        {'id': 'Log', 'type': 'log', 'name': 'Log', 'position': {'x': 1, 'y': 1}, 'config': {'inputMappings': {'message': text}}}]}]}


class LongTaskIdTests(unittest.TestCase):
    def test_task_files_keep_a_name_that_can_be_unpacked(self):
        from app.main import python_source_files
        project = _project('hi')
        project['tasks'] = [{**project['tasks'][0], 'id': 'x' * 250 + end} for end in ('a', 'b')]
        files = [name.rsplit('/', 1)[1] for name in python_source_files(project) if '/tasks/task_' in name]
        self.assertEqual(len(set(files)), 2)
        self.assertLess(max(map(len, files)), 100)


class HalfCharacterTests(unittest.TestCase):
    def setUp(self):
        from app.main import app
        self.client = TestClient(app, raise_server_exceptions=False, headers={'origin': 'http://testserver'})
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        workspace = patch.multiple(store, PROJECTS_DIR=root / 'projects', LEGACY_DB=root / 'missing.db')
        workspace.start()
        self.addCleanup(workspace.stop)

    def send(self, method, path, body):
        # json.dumps writes the half as \ud83d, just as JSON.stringify does in the browser.
        return self.client.request(method, path, content=json.dumps(body), headers=JSON_BODY)

    def test_an_answer_repeating_the_text_is_valid_json(self):
        from app.main import JSONResponse
        for text in (HALF, '\ude00', 'a' + HALF + 'b', '😀', 'ä€'):
            body = JSONResponse({'text': text}).body
            self.assertEqual(json.loads(body.decode('utf-8')), {'text': text})
        self.assertEqual(JSONResponse({'text': '😀'}).body, '{"text":"😀"}'.encode('utf-8'), 'whole characters are not escaped')

    def test_saving_a_project_names_the_place(self):
        response = self.send('POST', '/api/projects', _project('Total ' + HALF))
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()['detail']
        self.assertIn('half of a character', detail)
        self.assertIn('message', detail)
        self.assertNotIn('codec', detail)
        self.assertEqual(self.client.get('/api/projects/orders').status_code, 404, 'nothing was stored')

    def test_a_rejected_change_leaves_the_stored_project(self):
        self.assertEqual(self.send('POST', '/api/projects', _project('first 😀')).status_code, 200)
        response = self.send('PUT', '/api/projects/orders', _project('second ' + HALF))
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn('half of a character', response.json()['detail'])
        self.assertIn('first 😀', self.client.get('/api/projects/orders').text)
        self.assertNotIn('second', self.client.get('/api/projects/orders').text)

    def test_studio_tools_never_end_as_an_internal_error(self):
        for path, body in (
            ('/api/conditions/evaluate', {'expression': '${input.a} = "' + HALF + '"', 'context': {'input': {'a': HALF}}}),
            ('/api/mapper/template', {'template': HALF, 'context': {'a': HALF}, 'input': {'a': HALF}}),
            ('/api/transform-script/test', {'script': 'payload', 'input': {'a': HALF}}),
            ('/api/studio/port-check', {'port': HALF}),
        ):
            with self.subTest(path=path):
                response = self.send('POST', path, body)
                self.assertLess(response.status_code, 500, response.text)
                response.json()


if __name__ == '__main__':
    unittest.main()
