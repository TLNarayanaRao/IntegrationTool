"""Regression tests for AI Build design-asset parsing, rule inference and mapping plans."""
import base64
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from io import BytesIO
import json
import unittest
import zipfile

from openpyxl import Workbook
from openpyxl.styles import Font

from app.ai_build_assets import (_KnownFields, _calculation, _field, _open_workbook, _read_rule_sheet, _workbook,
                                 inspect_assets, prepare_assets)
from app.ai_rule_inference import generate_policy_samples, infer_rule
from app.ai_workbook_contracts import WorkbookContracts
from app.ai_workbook_rules import read_lookup_sheet, workbook_expression
from app.mapper_assistant import plan
from app.models import AIBuildAsset


def asset(name, data):
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode()
    elif isinstance(data, str):
        data = data.encode()
    return AIBuildAsset(name=name, content=base64.b64encode(data).decode())


def book_bytes(build):
    book = Workbook()
    build(book)
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def rewrite_part(content, part, change):
    source = zipfile.ZipFile(BytesIO(content))
    output = BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info)
            target.writestr(info.filename, change(data) if info.filename == part else data)
    return output.getvalue()


SOURCE = {'type': 'object', 'properties': {'order': {'type': 'object', 'properties': {
    'id': {'type': 'string'}, 'amount': {'type': 'number'}, 'code': {'type': 'string'}}}}}
TARGET = {'type': 'object', 'properties': {'out': {'type': 'object', 'properties': {
    'id': {'type': 'string'}, 'total': {'type': 'number'}}}}}


def schema_assets():
    return [asset('source.schema.json', SOURCE), asset('target.schema.json', TARGET)]


def mapping_sheet(sheet, *rows):
    sheet.append(['Source', 'Target', 'Transformation Rule'])
    for row in rows:
        sheet.append(list(row))


class WorkbookLayoutTests(unittest.TestCase):
    def test_hidden_helper_sheet_is_not_the_default_mapping_sheet(self):
        def build(book):
            helper = book.active
            helper.title = 'Lists'
            helper.append(['Allowed values'])
            helper.sheet_state = 'hidden'
            mapping_sheet(book.create_sheet('Mapping'), ('order.id', 'out.id', 'Copy'))
        content = book_bytes(build)
        result = prepare_assets('Map the order.', [*schema_assets(), asset('mapping.xlsx', content)])
        self.assertEqual([rule['target'] for rule in result['rules']], ['out.id'])
        self.assertEqual(inspect_assets([asset('mapping.xlsx', content)])['mapping.xlsx']['worksheets'], ['Mapping', 'Lists'])

    def test_formatted_blank_rows_below_the_mapping_rows_are_skipped(self):
        def build(book):
            mapping_sheet(book.active, ('order.id', 'out.id', 'Copy'))
            for row in range(3, 6001):
                book.active.cell(row=row, column=1).font = Font(bold=True)
        result = prepare_assets('Map the order.', [*schema_assets(), asset('mapping.xlsx', book_bytes(build))])
        self.assertEqual([rule['target'] for rule in result['rules']], ['out.id'])

    def test_more_than_5000_mapping_rows_are_still_rejected(self):
        content = book_bytes(lambda book: mapping_sheet(book.active, *[('order.id', 'out.id', 'Copy')] * 5001))
        with self.assertRaisesRegex(ValueError, 'up to 5,000 rows'):
            list(_workbook(content, '', {'Filters': [], 'Validations': []}))

    def test_rule_sheet_counts_rules_instead_of_physical_rows(self):
        def build(book):
            sheet = book.active
            sheet.title = 'Validations'
            sheet.append(['Condition', 'Message'])
            sheet.cell(row=300, column=1, value='${request.order.amount} > 100')
            sheet.cell(row=300, column=2, value='Too large')
        with closing(_open_workbook(book_bytes(build))) as book:
            rules = list(_read_rule_sheet(book['Validations'], SOURCE))
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0][1], 'Too large')

    def test_lookup_sheet_skips_formatted_blank_rows_and_counts_entries(self):
        def build(book):
            sheet = book.active
            sheet.title = 'Lookup codes'
            sheet.append(['Key', 'Value'])
            sheet.append(['007', 'Bond'])
            for row in range(3, 5200):
                sheet.cell(row=row, column=1).font = Font(bold=True)
        tables = {}
        with closing(_open_workbook(book_bytes(build))) as book:
            read_lookup_sheet(book['Lookup codes'], tables)
        self.assertEqual(tables['codes'], ({'*': {'007': 'Bond'}}, 'string'))

        def too_many(book):
            sheet = book.active
            sheet.title = 'Lookup codes'
            sheet.append(['Key', 'Value'])
            for index in range(5001):
                sheet.append([f'K{index}', 'v'])
        with closing(_open_workbook(book_bytes(too_many))) as book, self.assertRaisesRegex(ValueError, '5,000'):
            read_lookup_sheet(book['Lookup codes'], {})


class HostileWorkbookTests(unittest.TestCase):
    def base(self):
        return book_bytes(lambda book: mapping_sheet(book.active, ('order.id', 'out.id', 'Copy')))

    def test_non_utf8_workbook_parts_are_rejected_before_parsing(self):
        declaration = '<?xml version="1.0" encoding="cp037"?><!DOCTYPE x [<!ENTITY e "zz">]>'.encode('cp037')
        for label, change in (
                ('ebcdic', lambda data: declaration + data),
                ('utf-7', lambda data: b'<?xml version="1.0" encoding="UTF-7"?>+ADw-!DOCTYPE x+AD4-' + data),
                ('latin-1 bytes', lambda data: data.replace(b'</worksheet>', b'<!-- \xe9 --></worksheet>'))):
            with self.subTest(label):
                content = rewrite_part(self.base(), 'xl/worksheets/sheet1.xml', change)
                result = inspect_assets([asset('mapping.xlsx', content)])
                self.assertIn('unsupported XML declarations or encoding', result['mapping.xlsx']['error'])
                with self.assertRaisesRegex(ValueError, 'unsupported XML'):
                    list(_workbook(content, '', {'Filters': [], 'Validations': []}))

    def test_malformed_worksheet_xml_is_a_validation_error(self):
        content = rewrite_part(self.base(), 'xl/worksheets/sheet1.xml', lambda data: data.replace(b'</sheetData>', b'<row r="9"><c r="A9"></sheetData>'))
        with self.assertRaisesRegex(ValueError, 'readable .xlsx'):
            list(_workbook(content, '', {'Filters': [], 'Validations': []}))

    def test_upload_named_outside_the_project_reports_a_file_error(self):
        xsd = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="a" type="xs:string"/></xs:schema>'
        result = inspect_assets([asset('..\\..\\order.xsd', xsd), asset('other.xsd', xsd)])
        self.assertIn('error', result['..\\..\\order.xsd'])
        self.assertEqual(result['other.xsd']['roots'], [{'id': '{}a', 'label': 'a'}])


class ExactNumberTests(unittest.TestCase):
    def test_workbook_expression_keeps_written_decimal_digits(self):
        field = {'path': 'order.amount', 'type': 'number'}
        expression = workbook_expression('${order.amount} * 1.123456789012345678901', lambda path: field, 'order.amount', 'number')
        self.assertEqual(expression, 'multiply(${last.order.amount}, 1.123456789012345678901)')
        # Exact float spellings keep their existing canonical form.
        self.assertEqual(workbook_expression('${order.amount} * 1.50', lambda path: field, 'order.amount', 'number'),
                         'multiply(${last.order.amount}, 1.5)')
        self.assertEqual(workbook_expression('${order.amount} - -0.1', lambda path: field, 'order.amount', 'number'),
                         'subtract(${last.order.amount}, subtract(0, 0.1))')

    def test_calculation_keeps_written_decimal_digits(self):
        known = {'order.amount': {'path': 'order.amount', 'type': 'number', 'repeats': []}}
        target = {'type': 'number', 'repeats': []}
        self.assertEqual(_calculation('${order.amount} * 0.12345678901234567891', known, target, 2, 'order.amount'),
                         'multiply(${last.order.amount}, 0.12345678901234567891)')
        self.assertEqual(_calculation('${order.amount} * 2.5', known, target, 2, 'order.amount'),
                         'multiply(${last.order.amount}, 2.5)')

    def test_inferred_rules_keep_leading_zero_codes_as_text(self):
        self.assertEqual(infer_rule('Skip records when code is 007'), ('Filters', '${request.code} = "007"'))
        self.assertEqual(infer_rule('Skip records when zip is 02134'), ('Filters', '${request.zip} = "02134"'))
        self.assertEqual(infer_rule('Skip records when amount is 0'), ('Filters', '${request.amount} = 0'))
        self.assertEqual(infer_rule('Skip records when amount is above 10.5'), ('Filters', '${request.amount} > 10.5'))

    def test_inferred_rules_keep_exact_decimals_and_generate_fixtures(self):
        from app.ai_build_stages import compile_condition
        stage, condition = infer_rule('Reject orders when amount is greater than 12345678901234567.89')
        self.assertEqual((stage, condition), ('Validations', '${request.amount} > 12345678901234567.89'))
        rules = {'Filters': [], 'Validations': [(compile_condition('${request.order.amount} > 12345678901234567.89', 'test'), 'Too large')]}
        samples, missing = generate_policy_samples(rules)
        self.assertEqual(missing, [])
        self.assertEqual([sample.expected_outcome for sample in samples], ['accepted', 'validation-failed'])
        self.assertIn('12345678901234567.89', samples[0].content + samples[1].content)


class WorkbookContractTests(unittest.TestCase):
    def contracts(self, rows):
        contracts = WorkbookContracts()
        headers = ['source', 'target', 'transformationrule', 'sourcetype', 'sampleinput', 'targettype', 'sampleoutput']

        class Cell:
            def __init__(self, value):
                self.value, self.data_type = value, 'n'
        for index, row in enumerate(rows, 2):
            contracts.add('Mapping', index, headers, [Cell(value) for value in row], row[0], row[1], row[2])
        return contracts

    def test_number_samples_written_as_text_stay_exact(self):
        contracts = self.contracts([('order.amount', 'out.total', 'Copy', 'decimal', '12345678901234567.89', 'decimal', '12345678901234567.89')])
        list(contracts.documents())
        sample = contracts.example()
        self.assertEqual(sample['content'], '{"order": {"amount": 12345678901234567.89}}')
        self.assertEqual(sample['expected']['content'], '{"out": {"total": 12345678901234567.89}}')
        self.assertEqual(contracts.fields['source', 'order.amount'], ('number', Decimal('12345678901234567.89')))

    def test_date_columns_use_calendar_dates(self):
        day = datetime(2024, 1, 5)
        contracts = self.contracts([('order.day', 'out.day', 'Copy', 'date', day, 'date', day),
                                    ('order.at', 'out.at', 'Copy', 'datetime', datetime(2024, 1, 5, 9, 30), 'string', '2024-01-05T09:30:00')])
        list(contracts.documents())
        sample = contracts.example()
        self.assertEqual(json.loads(sample['content']), {'order': {'day': '2024-01-05', 'at': '2024-01-05T09:30:00'}})
        self.assertEqual(json.loads(sample['expected']['content']), {'out': {'day': '2024-01-05', 'at': '2024-01-05T09:30:00'}})


class TaskContractTests(unittest.TestCase):
    def test_recursive_custom_calls_do_not_abort_input_inference(self):
        from app.ai_task_contracts import infer_custom_inputs

        def task(name, *calls):
            steps = [dict(id='Start', type='start', config={})]
            steps.extend(dict(id=f'Call{index}', type='call_task', config=dict(taskId=child, inputMappings=bindings))
                         for index, (child, bindings) in enumerate(calls))
            return dict(id=name, name=name, activities=steps, input_schema={}, transitions=[])
        parent = task('Parent', ('Retry', {'n': '${input.n}'}), ('Child', {'count': '${input.n}'}))
        parent['input_schema'] = {'type': 'object', 'properties': {'n': {'type': 'integer'}}}
        retry = task('Retry', ('Retry', {'n': '${input.n}'}))
        child = task('Child')
        infer_custom_inputs({'project': {'tasks': [parent, retry, child]}})
        self.assertEqual(child['input_schema']['properties'], {'count': {'type': 'integer'}})
        self.assertEqual(retry['input_schema'], {})


class MappingPlanTests(unittest.TestCase):
    def test_rule_field_resolution_reuses_paths_but_sees_schema_changes(self):
        from app.ai_build_assets import _check_rule_fields
        shape = {'type': 'object', 'properties': {'order': {'type': 'object', 'properties': {'status': {'type': 'string'}}}}}
        condition = '${input.request.status} = "X"'
        self.assertEqual(_check_rule_fields(condition, shape, 'loc', infer=True), '${input.request.order.status} = "X"')
        self.assertEqual(_check_rule_fields(condition, shape, 'loc', infer=True), '${input.request.order.status} = "X"')
        # The same dict changed in place must not reuse the earlier field list.
        shape['properties']['billing'] = {'type': 'object', 'properties': {'status': {'type': 'string'}}}
        with self.assertRaisesRegex(ValueError, 'ambiguous field status'):
            _check_rule_fields(condition, shape, 'loc', infer=True)

    def test_suffix_resolution_matches_linear_scan(self):
        known = _KnownFields((path, {}) for path in ('a.b.id', 'c.b.id', 'a.name', 'x.y.z.code'))
        self.assertEqual(_field('name', known, 2, 'source'), 'a.name')
        self.assertEqual(_field('y.z.code', known, 2, 'source'), 'x.y.z.code')
        self.assertEqual(_field('c.b.id', known, 2, 'source'), 'c.b.id')
        with self.assertRaisesRegex(ValueError, 'ambiguous source field: b.id'):
            _field('b.id', known, 2, 'source')
        with self.assertRaisesRegex(ValueError, 'unknown or ambiguous'):
            _field('missing', known, 2, 'source')

    def test_protected_and_active_targets_with_many_existing_rules(self):
        properties = {f'group{g}': {'type': 'object', 'properties': {f'field{i}': {'type': 'string'} for i in range(50)}}
                      for g in range(20)}
        schema = {'type': 'object', 'properties': properties}
        existing = [{'target': f'group{g}.field{i}', 'source': '${last.x}'} for g in range(10) for i in range(50)]
        existing.append({'target': 'group10', 'operator': 'for-each', 'source': '${last.group10}', 'enabled': False})
        existing.append({'target': 'group11', 'constant': 'x'})
        result = plan(schema, schema, existing)
        status = {item['target']: item for item in result['recommendations']}
        self.assertEqual(status['group0.field0']['status'], 'protected')
        self.assertTrue(status['group0.field0']['active'])
        self.assertEqual(status['group10.field3']['status'], 'protected')
        self.assertFalse(status['group10.field3']['active'])
        self.assertTrue(status['group11.field3']['active'])
        self.assertEqual(status['group12.field3']['status'], 'suggested')
        self.assertEqual(result['summary']['protected'], 600)


if __name__ == '__main__':
    unittest.main()
