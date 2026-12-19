"""DataCompose audit: ${...} references in activity Input mappings and settings."""
import unittest

from app.mapper import execute, get_path
from app.models import Activity
from app.runtime import WorkflowRuntime


def context():
    return {'input': {'rows': [{'id': 1}, {'id': 2}, {'id': 3}], 'name': 'Ann', 'nil': None, 'zero': 0, 'empty': ''},
            'last': {}, 'vars': {'v': 'V'}, 'properties': {'env': 'dev'},
            'activities': {'Fetch': {'output': {'id': 'F1'}}}, 'resources': {}}


class MissingReferenceTests(unittest.TestCase):
    def setUp(self):
        self.runtime = WorkflowRuntime()

    def value(self, expression):
        return self.runtime.map_input_values({'x': expression}, context()).get('x', '<absent>')

    def test_a_missing_reference_is_null_not_an_empty_string(self):
        # An empty string would be written to a database column or message as real data.
        for expression in ('${input.missing}', '${input.rows[9].id}', '${Fetch.missing}', '${vars.none}', '${input.rows[0].id}'):
            with self.subTest(expression=expression):
                self.assertIsNone(self.value(expression))
        self.assertIsNone(self.value({'$rule': 'direct', 'source': '${input.missing}'}))
        self.assertEqual(self.value({'$rule': 'direct', 'source': '${input.missing}', 'omitMissing': True}), '<absent>')

    def test_present_values_keep_their_exact_type(self):
        for expression, expected in (('${input.nil}', None), ('${input.zero}', 0), ('${input.empty}', ''),
                                     ('${input.rows[2].id}', 2), ('${Fetch.id}', 'F1'), ('${properties.env}', 'dev')):
            with self.subTest(expression=expression):
                self.assertEqual(self.value(expression), expected)

    def test_text_templates_still_render_missing_values_as_empty_text(self):
        self.assertEqual(self.value('Hi ${input.name}${input.missing}!'), 'Hi Ann!')

    def test_a_path_through_an_array_selects_every_item_like_datacompose(self):
        self.assertEqual(self.value('${input.rows.id}'), [1, 2, 3])
        self.assertEqual(execute(context(), [{'target': 'x', 'source': '${input.rows.id}'}]), {'x': [1, 2, 3]})


class NegativeIndexTests(unittest.TestCase):
    def test_negative_positions_count_from_the_end(self):
        rows = {'rows': [{'id': 1}, {'id': 2}, {'id': 3}]}
        self.assertEqual(get_path(rows, 'rows[-1].id'), 3)
        self.assertEqual(get_path(rows, 'rows[-3].id'), 1)
        self.assertIsNone(get_path(rows, 'rows[-4].id'))
        self.assertEqual(WorkflowRuntime().map_input_values({'x': '${input.rows[-1].id}'}, context()), {'x': 3})
        self.assertEqual(execute(context(), [{'target': 'x', 'source': '${input.rows[-2].id}'}]), {'x': 2})


class SettingTemplateTests(unittest.TestCase):
    def test_text_with_references_belongs_in_input_mappings(self):
        # Settings only substitute ${properties.*} inside text: splicing runtime
        # data into SQL, commands or expressions would let data become code.
        # Input mappings build text from runtime data.
        activity = Activity(id='Log', name='Log', type='log', config={'message': 'env ${properties.env} ${input.name}'})
        self.assertEqual(WorkflowRuntime().resolve_activity_config(activity, context())['message'], 'env dev ${input.name}')
        mapped = WorkflowRuntime().map_input_values({'message': 'Order ${input.name} from ${Fetch.id} (${vars.v})'}, context())
        self.assertEqual(mapped, {'message': 'Order Ann from F1 (V)'})

    def test_whole_references_and_scripts_are_unchanged(self):
        activity = Activity(id='Log', name='Log', type='log', config={'message': '${input.rows}', 'script': 'x = "${input.name}"'})
        config = WorkflowRuntime().resolve_activity_config(activity, context())
        self.assertEqual(config['message'], [{'id': 1}, {'id': 2}, {'id': 3}])
        self.assertEqual(config['script'], 'x = "${input.name}"')


if __name__ == '__main__':
    unittest.main()
