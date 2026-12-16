import asyncio
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from app.ai_build_service import build_design, AIBuildRequest
from app.ai_build_assets import prepare_assets
from app.mapper import execute, transform_value
from backend.tests.test_ai_build_assets import asset


class WorkbookLookupTests(unittest.TestCase):
    prompt = 'Host POST /orders using a REST receiver. Parse JSON. Transform the request and return JSON.'

    def files(self, rule, rows, separate=False):
        def encode(name, book):
            stream = BytesIO()
            book.save(stream)
            book.close()
            return asset(name, stream.getvalue())

        source = {'orders': [{'sku': 'A', 'active': True}, {'sku': 'missing', 'active': False}]}
        target = {'items': [{'code': '1'}, {'code': '0'}]}
        files = [asset(name, json.dumps(value).encode()) for name, value in
                 [('source.json', source), ('target.json', target)]]
        sheet = Workbook()
        sheet.active.title = 'Fields'
        sheet.active.append(['Source', 'Target', 'Transformation Rule'])
        sheet.active.append(['orders.sku', 'items.code', rule])
        if separate:
            files.append(encode('fields.xlsx', sheet))
            sheet = Workbook()
            sheet.remove(sheet.active)
        table = sheet.create_sheet('Lookup Codes', 0)
        table.append(['Key', 'Value'])
        for row in rows:
            table.append(row)
        unused = sheet.create_sheet('Lookup Extra')
        unused.append(['Key', 'Value'])
        unused.append(['A', False])
        files.append(encode('mapping.xlsx', sheet))
        return files

    def test_nested_mapping_and_lazy_conditions(self):
        rule = 'IF(AND(${orders.active}, OR(NOT(${orders.sku} <> "A"), ${orders.sku} = "B")), LOOKUP(${orders.sku}, "Codes"), "0")'
        for separate in (True, False):
            with self.subTest(separate=separate), patch.dict('os.environ', {'OPENAI_API_KEY': ''}):
                req = AIBuildRequest(scope='project', requirement=self.prompt,
                                     design_assets=self.files(rule, [('A', '1')], separate))
                result = asyncio.run(build_design(req))
                preview = json.loads(result['automaticSampleResult']['output'])
                self.assertEqual(preview, {'items': [{'code': '1'}, {'code': '0'}]})
                mapper = next(a for t in result['project']['tasks'] for a in t['activities'] if a['type'] == 'mapper')
                self.assertEqual(mapper['config']['lookupTables'], {'Codes': {'A': '1'}})

    def test_errors_include_worksheet_or_mapping_location(self):
        for rows, name, error in [
            ([('A', '1'), ('A', '2')], 'Codes', 'Lookup Codes row 3'),
            ([('A', '=1+1')], 'Codes', 'Lookup Codes row 2'),
            ([('A', '1'), ('B', 2)], 'Codes', 'consistent value type'),
            ([('A', '1')], 'Missing', 'Workbook row 2.*Missing lookup worksheet'),
            ([('A', False)], 'Codes', 'Fallback for Codes must be boolean'),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                prepare_assets(self.prompt, self.files('LOOKUP(${orders.sku}, "' + name + '", "0")', rows))

    def test_named_strict_pipeline_and_optional_lookup(self):
        tables = {'Codes': {'001': False, '002': 0}}
        self.assertIs(transform_value('001', [{'name': 'requireLookup', 'args': ['Codes']}], tables), False)
        rules = [{'target': 'mapped', 'source': 'requireLookup(${input.code}, "Codes")'}]
        self.assertEqual(execute({'input': {'code': '002'}}, rules, {'lookupTables': tables}), {'mapped': 0})
        with self.assertRaisesRegex(ValueError, 'Codes'):
            execute({'input': {'code': 'absent'}}, rules, {'lookupTables': tables})
        rules[0]['source'] = 'lookupTable(${input.code}, "Codes", "default")'
        self.assertEqual(execute({'input': {'code': 'absent'}}, rules, {'lookupTables': tables}), {'mapped': 'default'})
