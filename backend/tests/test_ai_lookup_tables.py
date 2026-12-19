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

    def files(self, rule, rows, separate=False, profiles=False):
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
        table.append(['Key', 'Value'] + (['Environment'] if profiles else []))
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
                self.assertNotIn('lookupTables', mapper['config'])
                self.assertEqual(result['project']['lookup_tables'], {'Codes': {'*':{'A': '1'}}})

    def test_profile_lookup_generated_and_exercised(self):
        files = self.files('Look up in Codes, otherwise return "Other"',
                           [('A','Standard',None),('A','Test','qa'),('A','Live','prod')],profiles=True)
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}):
            result = asyncio.run(build_design(AIBuildRequest(scope='project',requirement=self.prompt,design_assets=files)))
        for sample, expected in zip([result['automaticSampleResult'], *result['profileSampleResults']],
                                    ['Standard','Live','Test'],strict=True):
            self.assertEqual(json.loads(sample['output']),{'items':[{'code':expected},{'code':'Other'}]})

    def test_inline_lookup_with_no_workbook(self):
        prompt = self.prompt + """
Lookup table Codes: {"A":"Active","I":"Inactive"}
Lookup table Codes for qa: {"A":"Test"}
Map field status to label using look up in Codes, otherwise return "Unknown"
"""
        uploads = [asset('source.json',b'{"status":"A"}'),asset('target.json',b'{"label":"Active"}')]
        with patch.dict('os.environ', {'OPENAI_API_KEY':''}):
            result = asyncio.run(build_design(AIBuildRequest(scope='project',requirement=prompt,design_assets=uploads)))
        self.assertEqual(json.loads(result['automaticSampleResult']['output']),{'label':'Active'})
        self.assertEqual(json.loads(result['profileSampleResults'][0]['output']),{'label':'Test'})
        self.assertEqual(result['project']['lookup_tables']['Codes']['qa'],{'A':'Test'})
        with self.assertRaisesRegex(ValueError, 'unique nonblank'):
            asyncio.run(build_design(AIBuildRequest(scope='project',requirement=prompt.replace('"I":','"A":'),design_assets=uploads)))

    def test_bad_profile_and_duplicate_alias(self):
        for rows, message in [([('A','X','stage')],'Environment'),
                              ([('A','X','production'),('A','Y','prod')],'duplicate key')]:
            with self.assertRaisesRegex(ValueError, message):
                prepare_assets(self.prompt, self.files('Look up in Codes',rows,profiles=True))

    def test_generated_router_uses_profile_in_run_debug_and_engine_python(self):
        import subprocess
        import sys
        import tempfile
        import zipfile
        from app.debugger import DebugManager
        from app.main import build_deployment_archive
        from app.models import Project
        from app.runtime import WorkflowRuntime

        files = self.files('Look up in Codes, otherwise return "Other"',
                           [('A','Standard',None),('A','Test','qa'),('A','Live','prod')], profiles=True)
        with patch.dict('os.environ', {'OPENAI_API_KEY':''}):
            result = asyncio.run(build_design(AIBuildRequest(scope='project', requirement=self.prompt, design_assets=files)))
        project = Project.model_validate(dict(id='lookup-qa', **result['project']))
        project.active_environment = 'qa'
        router = project.tasks[0]
        resources = {r.id:r for r in project.resources}
        event = {'body':{'orders':[{'sku':'A','active':True},{'sku':'missing','active':False}]}}
        expected = {'items':[{'code':'Test'},{'code':'Other'}]}

        async def verify():
            runtime = WorkflowRuntime()
            run = await runtime.run(router,event,resources=resources,project=project,
                                    entry_activity_id=router.activities[0].id,event_output=event)
            self.assertEqual(run.status, 'completed', run.logs)
            self.assertEqual(run.output['body'], expected)
            debug = DebugManager(runtime)
            sid = debug.start(project, router.id, event, resources, {}, [], environment='qa',
                              pause_on_error=False, test_mode=True)['sessionId']
            try:
                view = await debug.action(sid, 'continue')
                self.assertEqual(view['status'], 'completed', view.get('logs'))
                self.assertEqual(view['output']['body'], expected)
            finally:
                await debug.stop(sid)

        asyncio.run(verify())
        body = build_deployment_archive(project,'on-prem',['qa'],[router.id],'python-engine',None)[0]
        with tempfile.TemporaryDirectory() as directory, zipfile.ZipFile(BytesIO(body)) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['runtimeLookupTables'], ['Codes'])
            archive.extractall(directory)
            run = subprocess.run([sys.executable,'-B','-m','application.main','--environment','qa',
                                  '--task',router.id,'--input',json.dumps(event)],
                                 cwd=directory,text=True,capture_output=True,timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)['body'], expected)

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
