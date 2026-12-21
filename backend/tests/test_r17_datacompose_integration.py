"""DataCompose round 17: integration bugs and record-shaping functions.

Each bug below was reproduced before its fix (see the class docstrings); every case runs in
Map & Test, Studio Run, Debug and the exported Python engine with the same result."""
import asyncio
import json
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path

from app.data_formats import DataFormats
from app.main import mapper_test
from app.mapper import apply_function, evaluate_condition, execute
from tests import test_python_mapper_parity as parity  # module import: do not re-run its tests here

EXACT_JSON = ('{"orders":[{"id":"A","amount":12345678901234567.89,"qty":2},'
              '{"id":"B","amount":0.10000000000000000001,"qty":3},{"id":"A","amount":1.5,"qty":1}]}')
SINGLE_XML = '<Order id="9"><Item sku="X1"><Code>ABC</Code><Qty>2</Qty></Item></Order>'


def preview(source, sample_json=None, sample=None):
    payload = {'mappings': [{'target': 'out', 'source': source}]}
    payload.update({'inputJson': sample_json} if sample_json is not None else {'input': sample or {}})
    result = mapper_test(payload)
    if hasattr(result, 'body'):
        raise AssertionError(json.loads(result.body)['detail'])
    return result['output'].get('out')


def xml_document():
    return DataFormats().parse_xml_activity({'xmlString': SINGLE_XML}, {'last': SINGLE_XML})


class ExactDecimalRecordTests(unittest.TestCase):
    """Bug: amounts parsed exactly (HTTP/Kafka JSON bodies, NUMERIC columns) are Decimal values.
    sumBy, filterBy/partitionBy/sortBy, loop "Sort by" and every JSON record/document function
    (aggregate, dedupe, join, pivot, reconcile, jsonPointer/Patch/Diff, redactKeys) rejected them:
    "amount must be a finite number" or "A JSON value is required"."""

    def test_record_functions_accept_exact_amounts(self):
        from app.json_exact import loads_exact
        a, b, c = orders = loads_exact(EXACT_JSON)['orders']
        self.assertIsInstance(a['amount'], Decimal)
        cases = {
            'sumBy(${input.orders}, "amount")': Decimal('12345678901234569.49000000000000000001'),
            'pluck(filterBy(${input.orders}, "amount", "gt", 1), "id")': ['A', 'A'],
            'pluck(sortBy(${input.orders}, "amount", "desc"), "id")': ['A', 'A', 'B'],
            'partitionBy(${input.orders}, "amount", "lt", 2)': {'matched': [b, c], 'unmatched': [a]},
            'aggregateRecords(${input.orders}, ["/id"], [{"name":"t","op":"sum","path":"/amount"}])':
                [{'key': ['A'], 'count': 2, 'values': {'t': Decimal('12345678901234569.39')}},
                 {'key': ['B'], 'count': 1, 'values': {'t': Decimal('0.10000000000000000001')}}],
            'deduplicateRecords(${input.orders}, ["/amount"])': orders,
            'joinRecords(${input.orders}, ${input.orders}, ["/amount"], ["/amount"])': [{'left': row, 'right': row} for row in orders],
            'jsonPointer(${input}, "/orders/1/amount")': Decimal('0.10000000000000000001'),
            'jsonMergePatch(${input.orders[2]}, {"qty": null})': {'id': 'B', 'amount': Decimal('0.10000000000000000001')},
            'jsonDiff(${input.orders[1]}, ${input.orders[2]})': [
                {'op': 'replace', 'path': '/amount', 'value': Decimal('0.10000000000000000001')},
                {'op': 'replace', 'path': '/id', 'value': 'B'}, {'op': 'replace', 'path': '/qty', 'value': 3}],
            'redactKeys(${input.orders[1]}, ["qty"])': {'id': 'A', 'amount': Decimal('12345678901234567.89'), 'qty': '[REDACTED]'},
            'reconcileRecords(${input.orders}, ${input.orders}, ["/qty"])':
                {'inserted': [], 'updated': [], 'deleted': [], 'unchanged': orders},
            'pivotRecords(${input.orders}, ["/qty"], "/id", "/amount")':
                [{'key': [2], 'values': {'A': a['amount']}}, {'key': [3], 'values': {'B': b['amount']}}, {'key': [1], 'values': {'A': 1.5}}],
        }
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(preview(expression, EXACT_JSON), expected)

    def test_loop_sort_key_accepts_exact_amounts(self):
        output = mapper_test({'inputJson': EXACT_JSON, 'mappings': [
            {'target': 'rows', 'operator': 'for-each', 'source': '${input.orders}', 'sortBy': 'amount'},
            {'target': 'rows.id', 'source': '${input.orders.id}'}]})
        self.assertIsInstance(output, dict, getattr(output, 'body', b'').decode())
        self.assertEqual([row['id'] for row in output['output']['rows']], ['B', 'A', 'A'])


class SingleOccurrenceTests(unittest.TestCase):
    """Bug: shape-less XML gives one <Item> as an object and one <Code> as text. Sequence functions
    split the text into characters (join(Code, ",") was "A,B,C"; distinctValues/sort/flatten/
    subsequence gave ["A","B","C"]; groupBy grouped the object's keys) and record functions
    (filterBy, orderBy, maxBy, countBy, chunks, pluck, deduplicateRecords, indexBy ...) failed with
    "requires an array". One occurrence is now a one-item sequence, as in XPath and generated XSLT."""

    def test_one_xml_occurrence_is_a_one_item_sequence(self):
        document = xml_document()
        item = {'@sku': 'X1', 'Code': 'ABC', 'Qty': '2'}
        cases = {
            'join(${input.Order.Item.Code}, ",")': 'ABC',
            'distinctValues(${input.Order.Item.Code})': ['ABC'],
            'sort(${input.Order.Item.Code})': ['ABC'],
            'flatten(${input.Order.Item.Code})': ['ABC'],
            'subsequence(${input.Order.Item.Code}, 0, 2)': ['ABC'],
            'top(${input.Order.Item.Code}, 1)': ['ABC'],
            'groupBy(${input.Order.Item}, "Code")': [[item]],
            'filterBy(${input.Order.Item}, "Code", "eq", "ABC")': [item],
            'orderBy(${input.Order.Item}, "Code")': [item],
            'maxBy(${input.Order.Item}, "Code")': item,
            'countBy(${input.Order.Item}, "Code")': {'ABC': 1},
            'chunks(${input.Order.Item}, 2)': [[item]],
            'pluck(${input.Order.Item}, "Code")': ['ABC'],
            'deduplicateRecords(${input.Order.Item}, ["/Code"])': [item],
            'indexBy(${input.Order.Item}, "Code")': {'ABC': item},
            'nestRecords(${input.Order.Item}, "Code", "rest")': [{'Code': 'ABC', 'rest': [{'@sku': 'X1', 'Qty': '2'}]}],
        }
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(preview(expression, sample=document), expected)

    def test_no_occurrence_is_an_empty_sequence(self):
        for expression, expected in {'sumBy(${input.none}, "qty")': 0, 'filterBy(${input.none}, "q", "exists")': [],
                                     'countBy(${input.none}, "q")': {}, 'joinRecords(${input.none}, [], ["/a"], ["/a"])': []}.items():
            with self.subTest(expression=expression):
                self.assertEqual(execute({'input': {}}, [{'target': 'out', 'source': expression}])['out'], expected)


class ConversionTests(unittest.TestCase):
    def test_render_xml_writes_json_booleans(self):
        """Bug: renderXml wrote Python text: <active>True</active>, flag="False"."""
        self.assertEqual(apply_function('renderXml', {'@flag': False, 'active': True, 'n': None, 'amount': Decimal('0.10000000000000000001')}, ['r']),
                         '<r flag="false"><active>true</active><n /><amount>0.10000000000000000001</amount></r>')

    def test_number_targets_explain_blank_and_text_values(self):
        """Bug: a blank CSV/XML value mapped to a number target failed with Python's
        "could not convert string to float: ''"."""
        for value, target_type, message in (('', 'number', 'Cannot coerce empty text to number. Use default'),
                                            ('  ', 'integer', 'Cannot coerce empty text to integer'),
                                            ('12,50', 'decimal', "Cannot coerce '12,50' to decimal: expected numeric text")):
            with self.subTest(value=value, target_type=target_type), self.assertRaisesRegex(ValueError, message):
                execute({'input': {'v': value}}, [{'target': 'out', 'source': '${input.v}', 'targetType': target_type}])

    def test_large_integer_with_a_decimal_keeps_every_digit(self):
        """Bug: add(9007199254740993, 0.5) was 9007199254740994.0 (the integer was rounded to a float)."""
        self.assertEqual(apply_function('add', 9007199254740993, [0.5]), Decimal('9007199254740993.5'))
        self.assertEqual(apply_function('multiply', 12345678901234567, [0.5]), Decimal('6172839450617283.5'))
        self.assertEqual(apply_function('add', 9007199254740992, [0.0]), 9007199254740992.0)
        self.assertEqual(apply_function('add', 0.1, [0.2]), 0.3)  # ordinary amounts stay floats

    def test_boolean_text_compares_with_true_and_false(self):
        """Bug: XML and CSV carry booleans as text, so ${active} = true was always false and the flow
        silently took the Otherwise path."""
        values = {'t': 'true', 'u': 'TRUE', 'one': '1', 'f': 'false', 'zero': '0', 'other': 'yes'}
        resolve = lambda text: execute({'input': values}, [{'target': 'v', 'source': text}]).get('v')
        for condition, expected in (('${input.t} = true', True), ('${input.u} = true', True), ('${input.one} = true', True),
                                    ('${input.f} = false', True), ('${input.zero} != true', True), ('${input.t} != true', False),
                                    ('${input.other} = true', False), ('"true" = true', False), ('${input.t} = "true"', True)):
            with self.subTest(condition=condition):
                self.assertIs(evaluate_condition(condition, resolve), expected)
        self.assertTrue(apply_function('equal', 'true', [True]))
        self.assertFalse(apply_function('notEqual', 'false', [False]))


class FieldErrorTests(unittest.TestCase):
    """Bug: Run, Debug and the exported engine reported a mapping failure without the field, often as
    raw Python text ("could not convert string to float: ''"); Map & Test named rows[1].lines[2].qty."""
    sample = {'orders': [{'id': 'A', 'lines': [{'qty': '2'}, {'qty': ''}]}]}
    rules = [dict(target='rows', operator='for-each', source='${input.orders}'),
             dict(target='rows.lines', operator='for-each', source='${input.orders.lines}'),
             dict(target='rows.lines.qty', source='${input.orders.lines.qty}', targetType='number')]
    message = 'rows[1].lines[2].qty: Cannot coerce empty text to number'

    def test_map_and_test_names_the_field(self):
        result = mapper_test({'input': self.sample, 'mappings': self.rules})
        self.assertEqual(json.loads(result.body)['mappingErrors'][0]['target'], 'rows[1].lines[2].qty')

    def test_engine_names_the_field_and_keeps_the_exception_class(self):
        with self.assertRaisesRegex(ValueError, r'^rows\[1\]\.lines\[2\]\.qty: Cannot coerce'):
            execute({'input': self.sample}, self.rules)
        with self.assertRaisesRegex(ZeroDivisionError, r'^total: division by zero$'):
            execute({}, [{'target': 'total', 'source': 'divide(1, 0)'}])
        with self.assertRaisesRegex(ValueError, r'^rows\[2\]\.n: '):
            execute({'input': {'rows': [{'n': 1}, {'n': 'x'}]}}, [
                {'target': 'rows', 'operator': 'for-each', 'source': '${input.rows}'},
                {'target': 'rows.n', 'source': 'add(${input.rows.n}, 1)'}])

    def test_run_debug_and_export_name_the_field(self):
        from app.debugger import DebugManager
        from app.models import Project
        from app.raw_python import engine_python_files
        from app.runtime import WorkflowRuntime
        project = parity.PythonMapperParityTests.project(None, self.rules, {'result': '${last}'})

        async def studio():
            model = Project.model_validate(project)
            run = await WorkflowRuntime().run(model.tasks[0], self.sample, resources={}, project=model)
            debugger = DebugManager(WorkflowRuntime())
            session = debugger.start(model, 'main', self.sample, {}, {}, [], pause_on_error=True)['sessionId']
            view = await debugger.action(session, 'continue')
            return run, view
        run, view = asyncio.run(studio())
        self.assertEqual(run.status, 'failed')
        self.assertTrue(any(self.message in str(entry.get('message')) for entry in run.logs))
        self.assertEqual(view['status'], 'failed')
        self.assertIn(self.message, view['lastException']['message'])
        with tempfile.TemporaryDirectory() as directory:
            for name, body in engine_python_files(project, {'local': []}).items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            exported = parity.run_archive([sys.executable, '-m', 'application.main'], directory, self.sample)
        self.assertNotEqual(exported.returncode, 0)
        self.assertIn(self.message, exported.stderr + exported.stdout)


ROWS = [{'orderId': 'A1', 'customer': 'Ada', 'sku': 'X', 'qty': 2},
        {'orderId': 'B2', 'customer': 'Bo', 'sku': 'Y', 'qty': 1},
        {'orderId': 'A1', 'customer': 'Ada', 'sku': 'Z', 'qty': 5}]


class NestRecordsTests(unittest.TestCase):
    def test_flat_rows_become_headers_with_lines(self):
        self.assertEqual(apply_function('nestRecords', ROWS, [['orderId', 'customer'], 'lines']), [
            {'orderId': 'A1', 'customer': 'Ada', 'lines': [{'sku': 'X', 'qty': 2}, {'sku': 'Z', 'qty': 5}]},
            {'orderId': 'B2', 'customer': 'Bo', 'lines': [{'sku': 'Y', 'qty': 1}]}])
        self.assertEqual(apply_function('nestRecords', ROWS, ['orderId', 'skus', ['sku']]),
                         [{'orderId': 'A1', 'skus': [{'sku': 'X'}, {'sku': 'Z'}]}, {'orderId': 'B2', 'skus': [{'sku': 'Y'}]}])
        # Keys match by value: 1 and 1.0 are one order, "1" is another; a missing key groups with null.
        self.assertEqual(apply_function('nestRecords', [{'k': 1, 'v': 'a'}, {'k': 1.0, 'v': 'b'}, {'k': '1', 'v': 'c'}, {'v': 'd'}], ['k', 'items']),
                         [{'k': 1, 'items': [{'v': 'a'}, {'v': 'b'}]}, {'k': '1', 'items': [{'v': 'c'}]}, {'k': None, 'items': [{'v': 'd'}]}])

    def test_invalid_arguments_name_the_problem(self):
        for args, message in (([[], 'x'], 'keys must be'), ([['orderId'], 'orderId'], 'child name'),
                              ([['orderId'], 'lines', [1]], 'child fields'), ([['a', 'a'], 'x'], 'distinct')):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, message):
                apply_function('nestRecords', ROWS, args)
        with self.assertRaisesRegex(ValueError, 'record 2: expected an object'):
            apply_function('nestRecords', [{}, 'text'], ['a', 'b'])


class FlattenObjectTests(unittest.TestCase):
    document = {'id': 7, 'customer': {'name': 'Ada', 'tags': ['vip', 'eu']},
                'lines': [{'sku': 'X', 'price': Decimal('0.10000000000000000001')}, {'sku': 'Y', 'meta': {}}], 'notes': []}

    def test_round_trip(self):
        flat = apply_function('flattenObject', self.document)
        self.assertEqual(flat, {'id': 7, 'customer.name': 'Ada', 'customer.tags[1]': 'vip', 'customer.tags[2]': 'eu',
                                'lines[1].sku': 'X', 'lines[1].price': Decimal('0.10000000000000000001'),
                                'lines[2].sku': 'Y', 'lines[2].meta': {}, 'notes': []})
        self.assertEqual(apply_function('unflattenObject', flat), self.document)
        # Flattened keys are DataCompose paths.
        self.assertEqual(execute({'input': self.document}, [{'target': 'v', 'source': '${input.lines[2].sku}'}])['v'], flat['lines[2].sku'])
        keep = apply_function('flattenObject', self.document, ['_', 'keep'])
        self.assertEqual(keep['customer_tags'], ['vip', 'eu'])
        self.assertEqual(apply_function('unflattenObject', keep, ['_']), self.document)

    def test_arrays_of_records_and_sparse_positions(self):
        self.assertEqual(apply_function('flattenObject', [{'a': {'b': 1}}, {'a': {'b': 2}}]), [{'a.b': 1}, {'a.b': 2}])
        self.assertEqual(apply_function('unflattenObject', {'a[2]': 1, 'b.c': 2, 'b.d[1].e': 3, 'm[1][2]': 'x'}),
                         {'a': [None, 1], 'b': {'c': 2, 'd': [{'e': 3}]}, 'm': [[None, 'x']]})
        self.assertIsNone(apply_function('flattenObject', None))

    def test_conflicts_are_errors(self):
        for name, value, message in (('flattenObject', {'a.b': 1, 'a': {'b': 2}}, 'same key'),
                                     ('unflattenObject', {'a': 1, 'a.b': 2}, 'not an object'),
                                     ('unflattenObject', {'a[1]': 1, 'a.b': 2}, 'not an object'),
                                     ('unflattenObject', {'a.b': 1, 'a': {'b': 2}}, 'more than once'),
                                     ('flattenObject', 'text', 'expects an object')):
            with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, message):
                apply_function(name, value)
        with self.assertRaisesRegex(ValueError, 'separator'):
            apply_function('flattenObject', {}, ['['])


class ValidateRecordsTests(unittest.TestCase):
    rules = [{'rule': 'required', 'path': 'email'}, {'rule': 'pattern', 'path': 'email', 'pattern': '[^@]+@[^@]+'},
             {'rule': 'range', 'path': 'lines[*].qty', 'min': 1}, {'rule': 'allowed', 'path': 'country', 'values': ['US', 'DE']}]

    def test_collects_every_error_per_record(self):
        records = [{'email': 'a@b.co', 'country': 'US', 'lines': [{'qty': 1}]},
                   {'email': 'bad', 'country': 'FR', 'lines': [{'qty': 1}, {'qty': 0}]}, 'text']
        result = apply_function('validateRecords', records, [self.rules])
        self.assertEqual(result['accepted'], records[:1])
        self.assertEqual(result['errorCount'], 4)
        self.assertEqual(result['rejected'], [
            {'position': 2, 'record': records[1], 'errors': [
                {'path': '$.email', 'rule': 'pattern', 'message': 'Value does not match [^@]+@[^@]+'},
                {'path': '$.lines[1].qty', 'rule': 'range', 'message': 'Value must be >= 1'},
                {'path': '$.country', 'rule': 'allowed', 'message': 'Value is not one of the allowed values'}]},
            {'position': 3, 'record': 'text', 'errors': [{'path': '$', 'rule': 'type', 'message': 'Record must be an object'}]}])
        limited = apply_function('validateRecords', records[1:2], [self.rules, 1])
        self.assertEqual(len(limited['rejected'][0]['errors']), 1)
        # Rules may come from a property as JSON text.
        self.assertEqual(apply_function('validateRecords', records[:1], [json.dumps(self.rules)])['accepted'], records[:1])

    def test_rule_errors_are_mapping_errors(self):
        for args, message in (([[{'rule': 'nope', 'path': 'x'}]], 'unknown rule nope'), ([[]], 'at least one rule'),
                              ([self.rules, 0], 'maxErrors'), ([[{'rule': 'pattern', 'path': 'x', 'pattern': '('}]], 'pattern is invalid')):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, message):
                apply_function('validateRecords', [{}], args)


class EngineParityTests(unittest.TestCase):
    """The fixes and the new functions give one result in Map & Test, Run, Debug and the exported engine."""
    maxDiff = None
    project = parity.PythonMapperParityTests.project
    assert_studio = parity.PythonMapperParityTests.assert_studio

    sample = {'rows': ROWS, 'xmlItem': {'@sku': 'X1', 'Code': 'ABC'}, 'flag': 'true',
              'doc': {'id': 7, 'customer': {'name': 'Ada'}, 'lines': [{'sku': 'X'}, {'sku': 'Y'}]},
              'big': 9007199254740993}
    expressions = {
        'nested': 'nestRecords(${input.rows}, ["orderId", "customer"], "lines")',
        'flat': 'flattenObject(${input.doc})',
        'roundTrip': 'deepEqual(unflattenObject(flattenObject(${input.doc})), ${input.doc})',
        'checked': 'validateRecords(${input.rows}, [{"rule":"range","path":"qty","min":2}])',
        'codes': 'join(${input.xmlItem.Code}, ",")',
        'skus': 'pluck(${input.xmlItem}, "@sku")',
        'xml': 'renderXml({"ok": true}, "r")',
        'bigPlus': 'add(${input.big}, 0.5)',
        'flagIsTrue': 'equal(${input.flag}, true)',
    }
    expected = {
        'nested': [{'orderId': 'A1', 'customer': 'Ada', 'lines': [{'sku': 'X', 'qty': 2}, {'sku': 'Z', 'qty': 5}]},
                   {'orderId': 'B2', 'customer': 'Bo', 'lines': [{'sku': 'Y', 'qty': 1}]}],
        'flat': {'id': 7, 'customer.name': 'Ada', 'lines[1].sku': 'X', 'lines[2].sku': 'Y'},
        'roundTrip': True,
        'checked': {'accepted': [ROWS[0], ROWS[2]], 'rejected': [
            {'position': 2, 'errors': [{'path': '$.qty', 'message': 'Value must be >= 2', 'rule': 'range'}], 'record': ROWS[1]}],
            'errorCount': 1},
        'codes': 'ABC', 'skus': ['X1'], 'xml': '<r><ok>true</ok></r>', 'bigPlus': 9007199254740993.5, 'flagIsTrue': True,
    }

    def test_map_and_test_run_debug_and_export_match(self):
        mappings = [dict(target=key, source=value) for key, value in self.expressions.items()]
        mappings.append(dict(target='onlyIfFlag', operator='if', condition='${input.flag} = true', source='"yes"'))
        expected = {**self.expected, 'onlyIfFlag': 'yes'}
        exact = Decimal('9007199254740993.5')  # every digit kept; the JSON output writes it as written
        preview_output = mapper_test({'input': self.sample, 'mappings': mappings})['output']
        self.assertEqual(preview_output, {**expected, 'bigPlus': exact})
        project = self.project(mappings, {'result.composed': '${last}', **{'result.input.' + key: value for key, value in self.expressions.items()}})
        self.assert_studio(project, self.sample, {'composed': {**expected, 'bigPlus': exact}, 'input': {**self.expected, 'bigPlus': exact}})
        from app.raw_python import engine_python_files
        with tempfile.TemporaryDirectory() as directory:
            for name, body in engine_python_files(project, {'local': []}).items():
                path = Path(directory) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            run = parity.run_archive([sys.executable, '-m', 'application.main'], directory, self.sample)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('"bigPlus": 9007199254740993.5', run.stdout)
        from app.json_exact import loads_exact
        self.assertEqual(loads_exact(run.stdout), {'composed': {**expected, 'bigPlus': exact}, 'input': {**self.expected, 'bigPlus': exact}})


class ExportLinkingTests(unittest.TestCase):
    def test_validate_document_rules_are_linked_only_when_validate_records_is_used(self):
        from app.raw_python import engine_python_files
        project = parity.PythonMapperParityTests.project
        modules = lambda source: {Path(name).stem for name in engine_python_files(project(None, [{'target': 'v', 'source': source}]), {'local': []})}
        plain = modules('nestRecords(${input.rows}, "id", "items")')
        self.assertIn('mapping_shapes', plain)
        self.assertNotIn('data_quality', plain)
        self.assertIn('data_quality', modules('validate_Records(${input.rows}, [{"rule":"required","path":"id"}])'))


class PerformanceTests(unittest.TestCase):
    """Large inputs stay linear: 100,000 rows through each new function within generous bounds."""

    def test_large_inputs(self):
        rows = [{'orderId': f'O{index // 5}', 'customer': 'C', 'sku': f'S{index}', 'qty': index % 7,
                 'email': f'u{index}@example.com', 'amount': Decimal('0.10000000000000000001')} for index in range(100_000)]
        timings = {}
        for name, args in (('nestRecords', [['orderId', 'customer'], 'lines']), ('flattenObject', []),
                           ('validateRecords', [[{'rule': 'required', 'path': 'email'}, {'rule': 'range', 'path': 'qty', 'min': 0}]]),
                           ('sumBy', ['amount']), ('filterBy', ['amount', 'gt', 0])):
            started = time.perf_counter()
            result = apply_function(name, rows, args)
            timings[name] = time.perf_counter() - started
            self.assertTrue(result or result == 0, name)
        flat = apply_function('flattenObject', rows)
        started = time.perf_counter()
        self.assertEqual(apply_function('unflattenObject', flat)[-1], rows[-1])
        timings['unflattenObject'] = time.perf_counter() - started
        for name, seconds in timings.items():
            with self.subTest(name=name):
                self.assertLess(seconds, 15, f'{name} took {seconds:.2f} s for 100,000 rows')


if __name__ == '__main__':
    unittest.main()
