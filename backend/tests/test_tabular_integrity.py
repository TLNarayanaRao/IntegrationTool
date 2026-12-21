"""Keep column identity stable from workbook and CSV through transformation."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

from app.data_formats import execute_format
from app.excel_activity import read_excel
from app.script_transform import _decode_payload, ScriptTransformError
from app.transform_stream import execute_file, records
from backend.tests import test_python_mapper_parity as parity


class TabularIntegrity(unittest.TestCase):
    def assert_flow(self, kind, config, payload, output, expected):
        check = parity.PythonMapperParityTests()
        project = check.project(input_mappings={'result.value': output})
        task = project['tasks'][0]
        task['activities'].insert(1, dict(id='Read', name='Read', type=kind, config=config))
        task['transitions'] = [dict(id='a', source='Start', target='Read'),
                               dict(id='b', source='Read', target='End')]
        check.assert_studio(project, payload, {'value': expected})
        check.assert_exports(project, payload, {'value': expected}, test_zip=True)

    def test_flat_single_field_keeps_literal_dot(self):
        config = dict(operation='render', fields='customer.id', nestedRecords=False)
        for value in [0, 12, False, 'A']:
            payload = {'customer.id': value}
            actual = execute_format('flat', 'render', config, payload)
            # Booleans render with their JSON/XML spelling (r13), not Python's False.
            self.assertEqual(actual['text'], f'customer.id\n{"false" if value is False else value}\n')
        nested = execute_format('flat', 'render', dict(config, nestedRecords=True), {'customer': {'id': 0}})
        self.assertEqual(nested['text'], 'customer.id\n0\n')
        self.assert_flow('flat', config, {'customer.id': 12}, '${last.text}', 'customer.id\n12\n')

    @unittest.skipUnless(importlib.util.find_spec('openpyxl'), 'Excel support required')
    def test_excel_path_conflicts_and_limits(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.xlsx'
            book = Workbook()
            for headers in [('id', 'id'), ('order.id', 'order'), ('order', 'order.id'),
                            ('column2', None), ('id', 'customer..name'), ('order.id', 'order. id')]:
                sheet = book.create_sheet()
                sheet.append(headers)
                sheet.append([1, 2])
            valid = book.active
            valid.append(['order.id', 'order.paid'])
            valid.append([0, False])
            valid.append([1, True])
            book.save(path)
            book.close()
            cfg = dict(filePath=str(path), sheetName='Sheet', maximumRows=1)
            for index in range(1, 7):
                with self.subTest(index=index), self.assertRaisesRegex(ValueError, f'Sheet{index}.*column'):
                    read_excel(dict(cfg, sheetName=f'Sheet{index}'))
            for limit in [-1, 0.5, True]:
                with self.assertRaisesRegex(ValueError, 'maximumRows'):
                    read_excel(dict(cfg, maximumRows=limit))
            self.assertEqual(read_excel(dict(cfg, maximumRows=0))['sheets'][0]['rowCount'], 2)
            self.assert_flow('excel', dict(cfg, operation='read'), {}, '${last.sheets[1].rows}',
                             [{'order': {'id': 0, 'paid': False}}])

    def test_csv_stream_and_memory_consistency(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.csv'
            target = Path(directory) / 'output.jsonl'
            target.write_text('preserve')
            for text in ['a,a\n1,2', 'a, \n1,2', 'a,b\n1', 'a,b\n1,2,3', 'a,b\n1,"open']:
                source.write_text(text, encoding='utf-8')
                with self.subTest(text=text), self.assertRaises(ScriptTransformError):
                    _decode_payload(text, 'text/csv')
                with self.subTest(stream=text), self.assertRaises(ValueError):
                    execute_file(dict(streamInputFile=str(source), streamInputFormat='csv',
                                      streamOutputFile=str(target)), lambda value: value)
                self.assertEqual(target.read_text(), 'preserve')
                self.assertEqual(list(Path(directory).glob('.mina-transform-*')), [])
            text = '\ufeffid,name\r\n1,"one,\r\ntwo"\r\n2,\r\n'
            source.write_bytes(text.encode())
            expected = [{'id': '1', 'name': 'one,\r\ntwo'}, {'id': '2', 'name': ''}]
            self.assertEqual(list(records(source, 'csv', 256)), expected)
            self.assertEqual(_decode_payload(text, 'text/csv'), expected)
            self.assert_flow('script_transform', dict(operation='transform', inputMimeType='text/csv',
                script='%mina 2.0\noutput application/json\n---\npayload',
                inputMappings={'payload': '${input.csv}'}), {'csv': text}, '${last}', expected)
