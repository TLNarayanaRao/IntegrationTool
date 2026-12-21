"""Round 16 · Studio environment properties keep saving after a JSON text value.

A JSON property whose value is a JSON string ("text") was stored unquoted after
the first save; the next save ran json.loads('text') and refused the whole
project, so every autosave failed with a validation error.
"""
import unittest

from pydantic import ValidationError

from app.models import EnvironmentProperty, Project


class JsonPropertyRoundTrip(unittest.TestCase):
    def test_json_string_value_survives_repeated_saves(self):
        first = EnvironmentProperty(key='greeting', value='"hello"', data_type='json')
        self.assertEqual(first.value, 'hello')
        # The saved value is loaded and saved again, as every autosave does.
        second = EnvironmentProperty(**first.model_dump())
        self.assertEqual(second.value, 'hello')
        self.assertEqual(EnvironmentProperty(**second.model_dump()).value, 'hello')

    def test_json_text_is_still_parsed_and_plain_text_is_kept(self):
        self.assertEqual(EnvironmentProperty(key='limits', value='{"max": 5}', data_type='json').value, {'max': 5})
        self.assertEqual(EnvironmentProperty(key='limits', value='[1, 2]', data_type='json').value, [1, 2])
        self.assertEqual(EnvironmentProperty(key='note', value='not json', data_type='json').value, 'not json')

    def test_project_with_json_text_property_saves_twice(self):
        project = Project(id='r16-json', name='R16', tasks=[],
                          properties={'local': [{'key': 'note', 'value': 'plain words', 'data_type': 'json'}]})
        again = Project(**project.model_dump(mode='json'))
        self.assertEqual(again.properties['local'][0].value, 'plain words')

    def test_invalid_numbers_are_still_refused(self):
        with self.assertRaises(ValidationError):
            EnvironmentProperty(key='retry', value='3x', data_type='integer')


if __name__ == '__main__':
    unittest.main()
