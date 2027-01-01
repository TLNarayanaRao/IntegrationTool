"""Cleared fields, wrong kinds of values and large batches, for activities of every group."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from app.data_formats import DataFormats
from app.excel_activity import _enabled
from app.http_messages import response_message
from app.mapper import execute as execute_mapping
from app.models import Project
from app.platform_connectors import _bounded
from app.runtime import WorkflowRuntime
from app.schema_validation import ValidationBudgetExceeded, schema_errors
from app.text_safety import plain_message


def run(kind, operation, config=None, given=None):
    """One activity between Start and End, the way Studio Run executes it."""
    mappings = {key: '${input.%s}' % key for key in given or {}}
    project = Project.model_validate({
        'id': 'p', 'name': 'P', 'active_environment': 'dev', 'properties': {'dev': []}, 'resources': [],
        'tasks': [{'id': 't', 'name': 'T', 'kind': 'subtask', 'activities': [
            {'id': 's', 'type': 'start', 'name': 'S', 'position': {'x': 0, 'y': 0}, 'config': {}},
            {'id': 'a', 'type': kind, 'name': 'A', 'position': {'x': 0, 'y': 0},
             'config': {**(config or {}), 'operation': operation, 'inputMappings': mappings}},
            {'id': 'e', 'type': 'end', 'name': 'E', 'position': {'x': 0, 'y': 0}, 'config': {}}],
            'transitions': [{'id': '1', 'source': 's', 'target': 'a'}, {'id': '2', 'source': 'a', 'target': 'e'}]}]})
    result = asyncio.run(WorkflowRuntime().run(project.tasks[0], given or {}, {}, {}, project=project, environment='dev'))
    return result, ' '.join(item['message'] for item in result.logs if item.get('level') == 'ERROR')


class ClearedFields(unittest.TestCase):
    def test_a_cleared_switch_has_its_default(self):
        for owner in (WorkflowRuntime, DataFormats):
            for value in (None, ''):
                self.assertIs(owner.as_bool(value, True), True)
                self.assertIs(owner.as_bool(value), False)
            self.assertIs(owner.as_bool('false', True), False)
            self.assertIs(owner.as_bool(' TRUE '), True)
        self.assertTrue(_enabled({'includeHeader': ''}, 'includeHeader'))
        self.assertFalse(_enabled({'includeHeader': 'false'}, 'includeHeader'))

    def test_a_cleared_confirm_switch_still_fails_without_a_handle(self):
        for value in ('', None, True):
            result, message = run('confirm', 'acknowledge', {'failIfMissing': value})
            self.assertNotEqual(result.status, 'completed', value)
            self.assertIn('acknowledgement handle', message)
        self.assertEqual(run('confirm', 'acknowledge', {'failIfMissing': False})[0].status, 'completed')

    def test_flat_header_and_json_indent(self):
        rows = {'records': [{'id': 1}]}
        absent = run('flat', 'render', {'fields': 'id'}, rows)[0].output
        cleared = run('flat', 'render', {'fields': 'id', 'header': '', 'includeFinalLineSeparator': ''}, rows)[0].output
        self.assertEqual(absent, cleared)
        self.assertIn('\n  "a"', DataFormats().serialize_json({'a': 1}, {'indent': ''})['content'])
        with self.assertRaisesRegex(ValueError, 'indent'):
            DataFormats().serialize_json({'a': 1}, {'indent': 'x'})

    def test_status_limits_and_port(self):
        self.assertEqual(response_message({'statusCode': ''}, None)['statusCode'], 200)
        for value in ('', None):
            self.assertEqual(_bounded({'limit': value}, 'limit', 100, 1, 1000), 100)
        with self.assertRaises(ValueError):
            response_message({'statusCode': 'x'}, None)
        with self.assertRaises(ValueError):
            _bounded({'limit': 'x'}, 'limit', 100, 1, 1000)
        self.assertIn('needs a port', run('basic', 'mllp_send', {'host': '127.0.0.1', 'port': ''}, {'message': 'MSH|^~\\&|A\r'})[1])

    def test_native_xml_output_as_text(self):
        rules = [{'target': 'a', 'source': '${input.x}'}]
        for value in ('false', '', False, None):
            self.assertEqual(execute_mapping({'input': {'x': 1}}, rules, {'nativeXmlOutput': value}), {'a': 1})
        with self.assertRaisesRegex(ValueError, 'XSD'):
            execute_mapping({'input': {'x': 1}}, rules, {'nativeXmlOutput': 'true'})


class PlainMessages(unittest.TestCase):
    def message(self, action):
        try:
            action()
        except Exception as error:
            return WorkflowRuntime.error_text(error)
        self.fail('no error')

    def test_python_errors_are_explained(self):
        cases = [
            (lambda: int('abc'), "'abc' is not a whole number"), (lambda: float('1,5'), "'1,5' is not a number"),
            (lambda: int(float('nan')), 'The value is not a whole number'), (lambda: int([]), 'A number is needed, but the value is a list'),
            (lambda: float({}), 'A number is needed, but the value is an object'), (lambda: Path(5), 'A path is needed as text, but the value is a number'),
            (lambda: open('a\0b'), 'NUL character'), (lambda: '\ud83d'.encode(), 'half of an emoji'),
            (lambda: 'x\u20ac'.encode('latin-1'), 'at position 1 that latin-1 cannot write'),
            (lambda: (5).lower(), 'Text is needed, but the value is a number'), (lambda: {}[[]], 'One value is needed, but the setting is a list'),
        ]
        for action, expected in cases:
            self.assertIn(expected, self.message(action))

    def test_other_messages_stay_as_written(self):
        for text in ('ORA-00942: table or view does not exist', "Row 4: could not convert string to float: 'x'", '',
                     'server said: embedded null character in path', "'Order' object has no attribute 'total'"):
            self.assertEqual(plain_message(text), text)

    def test_fault_type_is_unchanged(self):
        try:
            int('abc')
        except ValueError as error:
            fault = WorkflowRuntime.fault_payload(error, 'a')
        self.assertEqual(fault['type'], 'ValueError')
        self.assertEqual(fault['message'], "'abc' is not a whole number")

    def test_avro_schema_errors(self):
        for schema, expected in (('"foo"', "type 'foo'"), ('{"a": 1}', "'type' is missing")):
            self.assertIn(expected, run('avro', 'render', {'avroSchema': schema}, {'value': [1]})[1])
        self.assertIn('ends before', run('avro', 'parse', {'avroSchema': '"string"', 'avroMode': 'datum'}, {'avroBytes': 'gA=='})[1])


class Files(unittest.TestCase):
    def test_number_paths_and_missing_source(self):
        with tempfile.TemporaryDirectory() as folder:
            for operation, config in (('read_batch_text', {'path': 7}), ('copy', {'path': str(Path(folder, '7')), 'destination': str(Path(folder, '8'))})):
                message = run('file', operation, config)[1]
                self.assertNotIn('PathLike', message)
                self.assertRegex(message, 'No such file|cannot find')
            Path(folder, 'a').write_text('x')
            self.assertNotIn('PathLike', run('file', 'compare_content', {'path': str(Path(folder, 'a')), 'comparisonPath': 7})[1])

    def test_state_file_must_be_a_path(self):
        _, message = run('basic', 'deduplicate', {'stateFile': {'a': 1}, 'namespace': 'n'}, {'messageKey': '1', 'payload': 1})
        self.assertIn('state file must be a path', message)


class LargeBatches(unittest.TestCase):
    SCHEMA = {'type': 'array', 'items': {'type': 'object', 'required': ['id'],
                                         'properties': {'id': {'type': 'integer'}, 'name': {'type': 'string'}}}}

    def test_validate_document_checks_a_whole_file_of_records(self):
        rows = [{'id': index, 'name': 'n'} for index in range(20000)]
        result, message = run('basic', 'validate_document', {'schemaText': json.dumps(self.SCHEMA)}, {'document': rows})
        self.assertEqual(result.status, 'completed', message)
        rows[-1]['id'] = 'x'
        self.assertNotEqual(run('basic', 'validate_document', {'schemaText': json.dumps(self.SCHEMA)}, {'document': rows})[0].status, 'completed')

    def test_an_http_request_keeps_the_small_budget(self):
        with self.assertRaises(ValidationBudgetExceeded):
            schema_errors([{'id': 1, 'name': 'n'}] * 20000, self.SCHEMA)


if __name__ == '__main__':
    unittest.main()
