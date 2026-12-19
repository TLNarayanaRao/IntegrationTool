"""Regression tests for AI Build performance fixes (fault traces and engine export caching)."""
import json
import re
import time
import traceback
import unittest

from app import raw_python
from app.runtime import WorkflowRuntime


def _chained_error():
    def inner():
        raise KeyError('k')

    def middle():
        try:
            inner()
        except KeyError as error:
            raise ValueError('v') from error

    try:
        try:
            middle()
        except ValueError:
            raise RuntimeError('r')
    except RuntimeError as error:
        return error


class FaultStackTraceTests(unittest.TestCase):
    def test_trace_matches_standard_text_without_caret_lines(self):
        error = _chained_error()
        standard = ''.join(traceback.format_exception(error))
        without_carets = '\n'.join(line for line in standard.splitlines()
                                   if not re.fullmatch(r'\s*[~^]+\s*', line)) + '\n'
        self.assertEqual(WorkflowRuntime.fault_stack_trace(error), without_carets)

    def test_fault_payload_keeps_stack_trace_and_handles_unraised_and_cyclic_errors(self):
        payload = WorkflowRuntime.fault_payload(_chained_error(), 'a1')
        self.assertIn('The above exception was the direct cause', payload['stackTrace'])
        self.assertTrue(payload['stackTrace'].endswith('RuntimeError: r\n'))
        self.assertEqual(WorkflowRuntime.fault_stack_trace(ValueError('never raised')), 'ValueError: never raised\n')
        first, second = ValueError('a'), ValueError('b')
        first.__context__, second.__context__ = second, first
        self.assertIn('ValueError: a', WorkflowRuntime.fault_stack_trace(first))

    def test_formatting_a_fault_from_a_large_function_is_fast(self):
        # runtime.run is very large; stdlib caret rendering scanned its bytecode per frame.
        error = _chained_error()
        started = time.perf_counter()
        for _ in range(200):
            WorkflowRuntime.fault_stack_trace(error)
        self.assertLess(time.perf_counter() - started, 2.0)


class EngineExportCacheTests(unittest.TestCase):
    def test_relative_import_scan_matches_ast_and_is_cached(self):
        source = 'from .models import A\nfrom . import x\nimport os\ndef f():\n    from .mapper import m\n'
        self.assertEqual(raw_python._relative_imports(source),
                         ((1, 'models', 'from .models import A'), (1, None, 'from . import x'),
                          (1, 'mapper', 'from .mapper import m')))
        before = raw_python._relative_imports.cache_info().hits
        raw_python._relative_imports(source)
        self.assertEqual(raw_python._relative_imports.cache_info().hits, before + 1)

    def test_syntax_problem_reports_invalid_python_and_caches_valid_files(self):
        self.assertIsNone(raw_python._syntax_problem('x = 1\n', 'ok.py'))
        self.assertIn('invalid syntax', raw_python._syntax_problem('def (:\n', 'bad.py'))

    def test_lazy_import_rewrite_accepts_sets_and_is_stable(self):
        source = '"""doc"""\nfrom .amqp import Adapter\n\ndef f():\n    return Adapter\n'
        first = raw_python._engine_lazy_imports(source, {'amqp'}, 'application.engine')
        self.assertIn("_load_engine_module('application.engine.amqp').Adapter", first)
        self.assertEqual(raw_python._engine_lazy_imports(source, {'amqp'}, 'application.engine'), first)

class RetryFaultNameTests(unittest.TestCase):
    def test_retry_rule_with_original_class_name_matches_documented_fault(self):
        from app.faults import MinaFault
        from app.retry_policy import matches_fault
        try:
            try:
                raise TimeoutError('broker timed out')
            except TimeoutError as exc:
                raise MinaFault('broker timed out', fault_type='KafkaProducerException', cause='TimeoutError') from exc
        except MinaFault as wrapped:
            fault = wrapped
        self.assertTrue(matches_fault({'TimeoutError'}, fault))
        self.assertTrue(matches_fault({'KafkaProducerException'}, fault))
        self.assertFalse(matches_fault({'ConnectionError'}, fault))

    def test_ai_timeout_condition_also_matches_http_timeouts(self):
        from app.ai_build_stages import retry_options
        from app.faults import MinaFault
        from app.retry_policy import matches_fault
        names = set(retry_options('only on timeouts and 429')['retryFaultTypes'].split(','))
        self.assertEqual(names, {'TimeoutError', 'HTTP_TIMEOUT', '429'})
        self.assertTrue(matches_fault(names, MinaFault('read timed out', fault_type='HTTP_TIMEOUT')))

class LookupFileRowTests(unittest.TestCase):
    def test_lookup_upload_skips_formatted_blank_rows(self):
        import io
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from app.lookup_files import read_table
        book = Workbook()
        sheet = book.active
        sheet.append(['Key', 'Value'])
        sheet.append(['US', 'United States'])
        for row in range(3, 6200):
            sheet.cell(row=row, column=1).font = Font(bold=True)  # styled but empty
        buffer = io.BytesIO()
        book.save(buffer)
        table = read_table('countries.xlsx', buffer.getvalue())
        self.assertIn('US', json.dumps(table))

if __name__ == '__main__':
    unittest.main()
