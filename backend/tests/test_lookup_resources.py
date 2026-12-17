import json
import unittest
from app.models import Project, LibraryPin
from app import integration_libraries as libs
from app.mapper import apply_function
from app.runtime import WorkflowRuntime
from app.lookup_files import read_table, write_table


class LookupTests(unittest.TestCase):
    def test_live_override_is_pinned_until_job_finishes(self):
        import asyncio
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests
        data = PythonMapperParityTests().project(input_mappings={'result.code':'requireLookup("X","Codes")'})
        project = Project.model_validate({**data, 'lookup_tables':{'Codes':{'*':{'X':'base'}}}})
        runtime = WorkflowRuntime()
        execute = runtime.execute

        def publish(value, environment='local'):
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(applicationId=project.id, environment=environment,
                                           tables={'Codes':{'X':value}})))
            tmp.replace(path)

        async def replace_during_job(activity, ctx):
            if activity.type == 'start':
                publish('second')
            return await execute(activity, ctx)

        def run():
            return asyncio.run(runtime.run(project.tasks[0], {}, project=project))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'tables.json'
            with patch.dict(os.environ, {'MINA_LOOKUP_FILE':str(path), 'MINA_DEPLOYMENT_ID':''}):
                publish('first')
                with patch.object(runtime, 'execute', side_effect=replace_during_job):
                    self.assertEqual(run().output, {'code':'first'})
                self.assertEqual(run().output, {'code':'second'})
                publish('wrong profile', 'qa')
                self.assertEqual(run().status, 'failed')
            self.assertEqual(run().output, {'code':'base'})

    def test_catalog_input_resolution(self):
        from pathlib import Path
        from app.models import Activity
        catalog = Path(__file__).parents[1] / 'app' / 'ai_activity_catalog.json'
        runtime = WorkflowRuntime()
        project = Project(id='test', name='Test', lookup_tables={'Codes':{'*':{'A':'common'},'qa':{'A':'QA'}}})
        for entry in json.loads(catalog.read_text(encoding='utf-8')):
            with self.subTest(activity=entry['label']):
                context = {'input':{'code':'A'}, 'context':{'environment':'qa'}, 'project':project,
                           'last':{}, 'activities':{}, 'properties':{}, 'vars':{}, 'resources':{}}
                activity = Activity(type=entry['type'], id='A', name='A',config={
                    'operation':entry.get('operation'),
                    'inputMappings':{'testLabel':'requireLookup(${input.code}, "Codes")'}})
                self.assertEqual(runtime.resolve_activity_config(activity,context)['testLabel'],'QA')

    def test_file_endpoint_roundtrip(self):
        from app.main import app
        from fastapi.testclient import TestClient
        rows = {'A': 'Alpha', '0001': 0, 'empty': '', 'false': False}
        with TestClient(app) as client:
            self.assertTrue(client.get('/api/lookups/status').json()['projectTables'])
            for fmt in ('xlsx', 'csv', 'json'):
                encoded = client.post('/api/lookups/export',params={'fmt':fmt},
                                      files={'file':('codes.json',json.dumps(rows))})
                self.assertEqual(encoded.status_code,200)
                decoded = client.post('/api/lookups/import',files={'file':('codes.'+fmt,encoded.content)})
                self.assertEqual(decoded.json(),rows)
            result = client.post('/api/lookups/import',files={'file':('bad.csv',b'Key,Value\na,1\na,2')})
            self.assertEqual(result.status_code,400)

    def test_resource_parity(self):
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests
        parity = PythonMapperParityTests()
        expressions = {
            'code': 'requireLookup(${input.country}, "Countries")',
            'key': 'reverseLookup("Canada", "Countries")',
            'tax': 'lookupTable(lookupKey(${input.country}, "USD"), "Taxes", 99)',
            'conditional': 'lookupIf(${input.country}, "Countries", false, "skip")',
            'fallback': 'lookupTable("missing", "Countries", "Unknown")',
        }
        data = parity.project([dict(target=k, source=v) for k,v in expressions.items()],
                              {'result.mapping':'${last}', 'result.local':expressions['code'],
                               'result.tax':expressions['tax']})
        data['lookup_tables'] = {'Countries':{'*':{'US':'United States','CA':'Canada'}, 'local':{'US':'USA'}},
                                 'Taxes':{'*':{'["US","USD"]':0}}}
        data['tasks'][0]['activities'][-1]['config']['lookupTables'] = {'Countries':{'US':'Legacy'}}
        expected = {'mapping':{'code':'USA','key':'CA','tax':0,'conditional':'skip','fallback':'Unknown'},
                    'local':'Legacy','tax':0}
        parity.assert_studio(data, {'country':'US'}, expected)
        parity.assert_exports(data, {'country':'US'}, expected, test_zip=True)

    def test_studio_archive_roundtrip(self):
        import io
        import subprocess
        import sys
        import tempfile
        import zipfile
        from app.main import build_deployment_archive
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests
        fixture = PythonMapperParityTests().project([{'target':'label','source':'requireLookup(${input.code}, "Codes")'}])
        fixture['lookup_tables'] = {'Codes':{'*':{'A':'base'}, 'qa':{'A':'test'}, 'production':{'A':'production-only'}}}
        fixture['tasks'][0]['activities'][1]['config']['testCases'] = [
            {'name':'test lookup','input':{'code':'A'},'expected':{'label':'test'}}]
        data, name, _, _ = build_deployment_archive(Project.model_validate(fixture),'on-prem',['qa'],['main'],'python-engine',None)
        self.assertTrue(name.endswith('.pympkg'))
        with tempfile.TemporaryDirectory() as directory, zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertNotIn(b'production-only', archive.read('application/project.py'))
            archive.extractall(directory)
            for args in (['-m','application.main','--task','main','--input','{"code":"A"}'],['run_tests.py']):
                run = subprocess.run([sys.executable,'-B',*args],cwd=directory,text=True,capture_output=True,timeout=45)
                self.assertEqual(run.returncode,0,run.stderr+run.stdout)
                self.assertIn('"test"',run.stdout)

    def test_profiles_and_isolation(self):
        project = Project(id='test',name='Test',lookup_tables={'A':{'*':{'a':1,'b':0}, 'qa':{'a':2}}})
        runtime = WorkflowRuntime()
        for env, expected in [('qa',2),('production',1),('qa',2)]:
            context = {'project':project,'context':{'environment':env}}
            self.assertEqual(runtime.resolve('requireLookup("a","A")', context), expected)
            self.assertEqual(runtime.resolve('lookupTable("b","A",9)',context), 0)
            self.assertIs(runtime.lookup_scope(context), runtime.lookup_scope(context))
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            apply_function('reverseLookup',1,['A'],lookup_tables={'A':{'a':1,'b':1}})

    def test_library_table_only(self):
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests
        owner = Project(id='source',name='Source',lookup_tables={'Codes':{'*':{'A':'published'}}})
        release = libs.publish(owner,'common','Common','1.0.0','',{'lookup_tables':['Codes']})
        release = libs.read_archive(libs.archive_bytes(release))
        pin = LibraryPin(alias='common',library=release.model_dump(),sha256=libs.digest(release))
        parity = PythonMapperParityTests()
        data = parity.project(input_mappings={'result.name':'requireLookup("A", "common:Codes")'})
        project = libs.pinned_project(Project.model_validate(data), [pin])
        parity.assert_studio(project.model_dump(), {}, {'name':'published'})
        parity.assert_exports(project.model_dump(), {}, {'name':'published'}, test_zip=True)
        self.assertFalse(libs.pinned_project(project, []).library_lookup_tables)

    def test_library_subtask_uses_its_own_codes(self):
        from backend.tests.test_python_mapper_parity import PythonMapperParityTests
        parity = PythonMapperParityTests()
        source = parity.project(input_mappings={'result.name':'requireLookup(${input.code}, "Codes")'})
        source['tasks'][0].update(kind='subtask', id='translate')
        source['lookup_tables'] = {'Codes':{'*':{'A':'library'}}}
        release = libs.publish(Project.model_validate(source),'common','Common','1.0.0','',
                               {'tasks':['translate'],'lookup_tables':['Codes']})
        pin = LibraryPin(alias='common',library=release.model_dump(),sha256=libs.digest(release))
        consumer = parity.project(input_mappings={'result.library':'${last.name}',
                                                   'result.owner':'requireLookup(${input.code}, "Codes")'})
        consumer['lookup_tables'] = {'Codes':{'*':{'A':'owner'}}}
        task = consumer['tasks'][0]
        task['activities'].insert(1,dict(id='Call',name='Call',type='call_task',
            config={'taskId':libs.asset_id('common', 'translate'),'inputMappings':{'payload':'${input}'}}))
        task['transitions'] = [dict(id='one',source='Start',target='Call'),dict(id='two',source='Call',target='End')]
        project = libs.pinned_project(Project.model_validate(consumer),[pin])
        for identity in ['consumer-one','consumer-two']:
            project.id=identity
            parity.assert_studio(project.model_dump(), {'code':'A'}, {'owner':'owner','library':'library'})
        parity.assert_exports(project.model_dump(), {'code':'A'}, {'owner':'owner','library':'library'}, test_zip=True)

    def test_files(self):
        rows = {'001':0,'US':False,'CA':'Canada','=X':'=1+1','weird,code':{'a':True},'empty':''}
        for fmt in ('csv','xlsx','json'):
            with self.subTest(fmt=fmt):
                self.assertEqual(read_table('codes.'+fmt,write_table(fmt,json.dumps(rows).encode())),rows)
        for name,body in [('x.json',b'{"a":1,"a":2}'),('x.csv',b'Key,Value\na,1\na,2')]:
            with self.assertRaisesRegex(ValueError,'Duplicate'):
                read_table(name,body)

