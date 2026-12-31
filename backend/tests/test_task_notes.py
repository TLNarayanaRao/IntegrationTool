"""Canvas notes: saved with a task, ignored by every engine."""
import asyncio
import unittest

import httpx
from pydantic import ValidationError

from app.main import app
from app.models import Project, TaskDefinition
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime
from backend.tests.test_cp_engine_hooks import task

NOTE = {'id': 'n1', 'text': 'Ask the owner: ${input.secret} </script>', 'x': 10, 'y': 20, 'width': 220, 'height': 120, 'color': 'pink'}


def definition(notes=None):
    value = task('t', [('start', 'start', {}), ('end', 'end', {'inputMappings': {'word': '${input.word}'}})])
    return {**value, 'notes': notes} if notes is not None else value


class TaskNoteTests(unittest.TestCase):
    def test_a_note_survives_a_round_trip(self):
        self.assertEqual(TaskDefinition.model_validate(definition([NOTE])).model_dump()['notes'], [NOTE])

    def test_a_task_without_notes_is_saved_as_before(self):
        for value in (definition(), definition([])):
            self.assertNotIn('notes', TaskDefinition.model_validate(value).model_dump())
            self.assertNotIn('"notes"', TaskDefinition.model_validate(value).model_dump_json())

    def test_missing_values_get_defaults(self):
        note = TaskDefinition.model_validate(definition([{'id': 'n'}])).notes[0]
        self.assertEqual((note.text, note.x, note.y, note.width, note.height, note.color), ('', 80, 80, 200, 110, 'yellow'))

    def test_unusable_notes_are_refused(self):
        for change in ({'id': ''}, {'text': 'x' * 4001}, {'x': -1}, {'y': float('nan')}, {'width': 0}, {'height': 99999}, {'color': 'red'}, {'x': float('inf')}):
            with self.subTest(change), self.assertRaises(ValidationError):
                TaskDefinition.model_validate(definition([{**NOTE, **change}]))

    def test_the_number_of_notes_is_limited(self):
        many = [{**NOTE, 'id': str(index)} for index in range(201)]
        self.assertEqual(len(TaskDefinition.model_validate(definition(many[:200])).notes), 200)
        with self.assertRaises(ValidationError):
            TaskDefinition.model_validate(definition(many))

    def test_an_export_is_the_same_with_and_without_notes(self):
        def files(notes):
            project = Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [definition(notes)]})
            return engine_python_files(project.model_dump(), {'local': []})
        self.assertEqual(files([NOTE]), files(None))

    def test_a_run_ignores_notes(self):
        result = asyncio.run(WorkflowRuntime().run(TaskDefinition.model_validate(definition([NOTE])), {'word': 'hi'}, {}, {}, environment='local'))
        self.assertEqual((result.status, result.output), ('completed', {'word': 'hi'}))

    def test_studio_saves_and_loads_notes(self):
        async def check():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://studio.test') as client:
                url = '/api/projects/notes-round-trip'
                try:
                    saved = await client.put(url, json={'id': 'notes-round-trip', 'name': 'Notes', 'tasks': [definition([NOTE])]})
                    self.assertEqual(saved.status_code, 200, saved.text)
                    self.assertEqual((await client.get(url)).json()['tasks'][0]['notes'], [NOTE])
                finally:
                    await client.delete(url)
        asyncio.run(check())


if __name__ == '__main__':
    unittest.main()
