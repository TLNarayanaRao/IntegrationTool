"""Regression tests from the data, format and transformation activity audit."""
import asyncio
import os
import shutil
import sys
import tempfile
import types
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from app.data_formats import DataFormats
from app.faults import MinaFault

AMOUNT = '12345678901234567.89'


def run_format(kind, operation, cfg, last=None):
    return DataFormats().run_format(kind, operation, {'operation': operation, **cfg}, {'last': last})


class JsonFormatTests(unittest.TestCase):
    def test_parse_keeps_decimals_a_float_would_round(self):
        value = run_format('json', 'parse', {'jsonString': f'{{"a":{AMOUNT},"b":1.10,"c":100,"d":0.5}}'})
        self.assertEqual(value['a'], Decimal(AMOUNT))
        self.assertEqual((value['b'], type(value['b'])), (1.1, float))
        self.assertEqual((value['c'], type(value['c'])), (100, int))
        rendered = run_format('json', 'render', {'value': value, 'prettyPrint': False})
        self.assertEqual(rendered['jsonString'], f'{{"a":{AMOUNT},"b":1.1,"c":100,"d":0.5}}')

    def test_parse_accepts_a_leading_byte_order_mark_in_text(self):
        self.assertEqual(run_format('json', 'parse', {'jsonString': '\ufeff{"a":1}'}), {'a': 1})


class FlatFormatTests(unittest.TestCase):
    def test_decimal_field_parses_exactly_instead_of_failing(self):
        result = run_format('flat', 'parse', {'text': f'id,amt\r\n1,{AMOUNT}\r\n2,1.10\r\n', 'fieldTypes': 'integer,decimal'})
        self.assertEqual([row['amt'] for row in result['records']], [Decimal(AMOUNT), 1.1])
        rendered = run_format('flat', 'render', {'records': result['records'], 'fieldTypes': 'integer,decimal'})
        self.assertEqual(rendered['text'], f'id,amt\n1,{AMOUNT}\n2,1.1\n')

    def test_text_byte_order_mark_is_not_part_of_the_first_header(self):
        result = run_format('flat', 'parse', {'text': '\ufeffid,name\n1,é\n'})
        self.assertEqual(result['fields'], ['id', 'name'])
        self.assertEqual(result['records'], [{'id': '1', 'name': 'é'}])

    def test_json_column_keeps_exact_decimals_on_parse_and_render(self):
        cfg = {'fields': 'a,b', 'fieldTypes': 'integer,json'}
        parsed = run_format('flat', 'parse', {**cfg, 'text': f'a,b\n1,"{{""x"":{AMOUNT}}}"\n'})
        self.assertEqual(parsed['records'], [{'a': 1, 'b': {'x': Decimal(AMOUNT)}}])
        rendered = run_format('flat', 'render', {**cfg, 'records': parsed['records']})
        self.assertEqual(rendered['text'], f'a,b\n1,"{{""x"":{AMOUNT}}}"\n')

    def test_extra_record_fields_are_rejected_only_in_strict_mode(self):
        records = [{'a': 1, 'b': 2, 'extra': 3}]
        self.assertEqual(run_format('flat', 'render', {'records': records, 'fields': 'a,b'})['text'], 'a,b\n1,2\n')
        with self.assertRaises(MinaFault) as caught:
            run_format('flat', 'render', {'records': records, 'fields': 'a,b', 'strictColumns': True})
        self.assertEqual(caught.exception.fault_type, 'RenderDataException')


class ScriptTransformTests(unittest.TestCase):
    SCRIPT = '%mina 2.0\noutput application/json\n---\npayload'

    def test_json_input_keeps_decimals_and_ignores_byte_order_mark(self):
        from app.script_transform import execute
        self.assertEqual(execute(self.SCRIPT, payload=f'{{"a":{AMOUNT},"b":1.10}}', input_mime_type='application/json'),
                         {'a': Decimal(AMOUNT), 'b': 1.1})
        self.assertEqual(execute(self.SCRIPT, payload=b'\xef\xbb\xbf{"a":1}', input_mime_type='application/json'), {'a': 1})

    def test_documented_execution_and_output_fault_types(self):
        from app.script_transform import ScriptTransformError, execute
        with self.assertRaises(ScriptTransformError) as caught:
            execute(self.SCRIPT, payload='{not json', input_mime_type='application/json')
        self.assertEqual(caught.exception.fault_type, 'SCRIPT_TRANSFORM_EXECUTION')
        with self.assertRaises(ScriptTransformError) as caught:
            execute('%mina 2.0\noutput application/xml\n---\n[1, 2]', payload={})
        self.assertEqual(caught.exception.fault_type, 'SCRIPT_TRANSFORM_OUTPUT')
        with self.assertRaises(ScriptTransformError) as caught:
            execute('%mina 2.0\noutput application/json\n---\npayload +', payload={})
        self.assertIsNone(getattr(caught.exception, 'fault_type', None))  # Runtime maps this to SCRIPT_TRANSFORM_SYNTAX.


class MapperTests(unittest.TestCase):
    def test_json_parse_function_keeps_exact_decimals(self):
        from app.mapper import apply_function
        self.assertEqual(apply_function('jsonParse', f'{{"a":{AMOUNT},"b":1.5}}'), {'a': Decimal(AMOUNT), 'b': 1.5})


class StateTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_replay_and_aggregate_return_exact_decimals(self):
        from app.message_state import operate
        cfg = {'stateFile': os.path.join(self.folder, 'state.sqlite3'), 'namespace': 'audit'}
        claim = operate('deduplicate', {**cfg, 'messageKey': 'k1'}, {'amount': Decimal(AMOUNT)})
        operate('message_receipt', {**cfg, 'messageKey': 'k1', 'claimToken': claim['claimToken'], 'action': 'fail'}, None)
        replay = operate('replay_messages', cfg, None)
        self.assertEqual(replay['messages'][0]['payload'], {'amount': Decimal(AMOUNT)})
        group = operate('aggregate_messages', {**cfg, 'correlationKey': 'g', 'messageId': '1', 'expectedCount': 1},
                        {'amount': Decimal(AMOUNT)})
        self.assertEqual(group['records'], [{'amount': Decimal(AMOUNT)}])

    def test_watermark_saves_and_reads_an_exact_decimal(self):
        from app.watermark_state import WatermarkStateError, execute
        cfg = {'watermarkNamespace': 'n', 'watermarkKey': 'k', 'watermarkStore': os.path.join(self.folder, 'w.sqlite3')}
        saved = execute('watermark_save', {**cfg, 'expectedVersion': 0, 'watermark': {'id': Decimal(AMOUNT), 'n': 1.5}})
        self.assertTrue(saved['saved'])
        self.assertEqual(execute('watermark_read', cfg)['watermark'], {'id': Decimal(AMOUNT), 'n': 1.5})
        with self.assertRaises(WatermarkStateError):
            execute('watermark_save', {**cfg, 'expectedVersion': 1, 'watermark': Decimal('NaN')})


class RecordToolTests(unittest.TestCase):
    def test_join_accepts_exact_decimal_keys(self):
        from app.record_tools import execute
        result = execute('join_records', {'records': [{'id': 1}, {'id': 2.5}],
                                          'referenceRows': [{'id': Decimal('1'), 'n': 'a'}, {'id': Decimal('2.50'), 'n': 'b'}]})
        self.assertEqual([pair['match']['n'] for pair in result['joined']], ['a', 'b'])
        self.assertEqual(result['matchedCount'], 2)

    def test_compare_treats_equal_decimal_and_float_amounts_as_unchanged(self):
        from app.record_tools import execute
        result = execute('compare_records', {'previousRows': [{'id': 1, 'amt': Decimal('10.50')}, {'id': 2, 'amt': Decimal('1')}],
                                             'currentRows': [{'id': 1, 'amt': 10.5}, {'id': 2, 'amt': True}]})
        self.assertEqual(result['unchangedCount'], 1)
        self.assertEqual(len(result['updated']), 1)  # A boolean never equals the number 1.


class ExcelTests(unittest.TestCase):
    def test_legacy_xls_cells_use_the_same_types_as_xlsx(self):
        import xlrd
        from app.excel_activity import read_excel

        def cell(ctype, value):
            return types.SimpleNamespace(ctype=ctype, value=value)

        rows = [[cell(1, 'id'), cell(1, 'when'), cell(1, 'ok'), cell(1, 'blank')],
                [cell(2, 1.0), cell(3, 45291.5), cell(4, 1), cell(6, '')]]
        sheet = types.SimpleNamespace(nrows=2, ncols=4, row=lambda index: rows[index],
                                      row_values=lambda index: [item.value for item in rows[index]])

        class Book:
            datemode = 0
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def sheet_names(self): return ['S']
            def sheet_by_name(self, name): return sheet

        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        path = folder / 'legacy.xls'
        path.write_bytes(b'placeholder')
        with patch.object(xlrd, 'open_workbook', return_value=Book()):
            result = read_excel({'filePath': str(path)})
        self.assertEqual(result['sheets'][0]['rows'],
                         [{'id': 1, 'when': datetime(2023, 12, 31, 12), 'ok': True, 'blank': None}])


class PythonInvokeTests(unittest.TestCase):
    def invoke(self, cfg, payload=None):
        from app.runtime import WorkflowRuntime
        return asyncio.run(WorkflowRuntime().python_worker(cfg, payload))

    def test_documented_fault_types(self):
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'function': 'run', 'sourceCode': 'def run(value):\n    raise ValueError("bad value")\n'})
        self.assertEqual((caught.exception.fault_type, str(caught.exception)), ('PYTHON_INVOCATION', 'bad value'))
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'function': 'run', 'sourceCode': 'def run(:\n'})
        self.assertEqual(caught.exception.fault_type, 'PYTHON_IMPORT')
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'function': 'missing', 'sourceCode': 'def run(value): return value\n'})
        self.assertEqual(caught.exception.fault_type, 'PYTHON_IMPORT')
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'function': 'run'})
        self.assertEqual(caught.exception.fault_type, 'PYTHON_IMPORT')
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'function': 'run', 'timeout': 0.2, 'sourceCode': 'import time\ndef run(value):\n    time.sleep(1)\n'})
        self.assertEqual(caught.exception.fault_type, 'PYTHON_INVOCATION')

    def test_file_mode_uses_the_artifact_instead_of_stale_inline_source(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / 'audit_module.py').write_text('def run(value):\n    return {"from": "file", "value": value}\n', encoding='utf-8')
        stale = 'def run(value):\n    return {"from": "inline"}\n'
        result = self.invoke({'mode': 'Python file / package', 'artifactPath': str(folder / 'audit_module.py'),
                              'function': 'run', 'sourceCode': stale}, 7)
        self.assertEqual(result['result'], {'from': 'file', 'value': 7})
        inline = self.invoke({'mode': 'Inline source', 'artifactPath': str(folder / 'audit_module.py'), 'function': 'run', 'sourceCode': stale})
        self.assertEqual(inline['result'], {'from': 'inline'})


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'A JDK is required')
class JavaInvokeTests(unittest.TestCase):
    SOURCE = ('public class AuditJava { public static String echo(String value) { return value; } '
              'public static String fail(String value) { throw new IllegalStateException("bad " + value); } }')

    def invoke(self, cfg, payload=None):
        from app.java_activity import java_invoke
        return asyncio.run(java_invoke({'className': 'AuditJava', **cfg}, payload))

    def test_documented_fault_types_and_json_arguments(self):
        self.assertEqual(self.invoke({'method': 'echo', 'sourceCode': self.SOURCE}, None)['methodReturnValue'], None)
        self.assertEqual(self.invoke({'method': 'echo', 'sourceCode': self.SOURCE, 'parameters': [True]})['methodReturnValue'], True)
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'method': 'fail', 'sourceCode': self.SOURCE, 'parameters': ['x']})
        self.assertEqual(caught.exception.fault_type, 'JAVA_INVOCATION')
        self.assertIn('bad x', str(caught.exception))
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'method': 'missing', 'sourceCode': self.SOURCE, 'parameters': ['x']})
        self.assertEqual(caught.exception.fault_type, 'JAVA_CLASS_NOT_FOUND')
        with self.assertRaises(MinaFault) as caught:
            self.invoke({'method': 'echo', 'artifactPath': ''})
        self.assertEqual(caught.exception.fault_type, 'JAVA_CLASS_NOT_FOUND')

    def test_jar_mode_uses_the_artifact_instead_of_stale_inline_source(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        java = folder / 'AuditJava.java'
        java.write_text(self.SOURCE.replace('return value;', 'return "file:" + value;'), encoding='utf-8')
        result = self.invoke({'mode': 'JAR / class', 'artifactPath': str(java), 'method': 'echo',
                              'sourceCode': self.SOURCE, 'parameters': ['v']})
        self.assertEqual(result['methodReturnValue'], 'file:v')


if __name__ == '__main__':
    unittest.main()
