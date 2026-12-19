import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from app.ai_build_service import AIBuildRequest, build_design
from app.control_totals import execute
from app.debugger import DebugManager
from app.faults import MinaFault
from app.main import build_deployment_archive
from app.models import Project
from app.runtime import WorkflowRuntime
from backend.tests.test_ai_request_filters import asset


class ControlTotalTests(unittest.TestCase):
    data = {'lines':[{'amount':'0.10'}, {'amount':'0.20'}], 'lineCount':2, 'total':'0.30'}
    prompt = """Host POST /orders using an HTTP Listener. Parse JSON.
Check the count of lines against lineCount.
Validate that the sum of lines.amount matches total within 0.01."""

    def design(self, prompt=None, data=None):
        with patch.dict(os.environ, {'OPENAI_API_KEY':''}):
            return asyncio.run(build_design(AIBuildRequest(scope='project', router_framework=True,
                requirement=prompt or self.prompt, design_assets=[asset('source.json', json.dumps(data or self.data).encode())])))

    def test_decimal_boundaries_and_invalid_values(self):
        config = dict(records=[{'price':{'net':'0.1'}},{'price':{'net':'0.2'}}],
                      expectedCount=2,amountPath='price.net',expectedTotal='0.31',tolerance='0.01')
        report = execute(config)
        self.assertEqual(report['actualTotal'],'0.3')
        self.assertEqual(report['difference'],'-0.01')
        self.assertTrue(report['valid'])
        self.assertTrue(execute(dict(records=[],expectedCount=0,expectedTotal=0))['valid'])
        self.assertTrue(execute(dict(records=[-1,1],expectedTotal=0))['valid'])
        for bad in [dict(tolerance=-1),dict(records=[{}]),dict(expectedCount=True),dict(expectedTotal='NaN'),
                    dict(tolerance=0),dict(expectedTotal=None),dict(records=None)]:
            with self.subTest(bad=bad),self.assertRaises(MinaFault):
                execute({**config,**bad})
        self.assertEqual(len(execute(dict(config, expectedCount=3,expectedTotal=5,onMismatch='Report'))['errors']),2)

    def test_generated_checks_block_publication_and_preserve_input(self):
        result = self.design(self.prompt+'\nSend to Kafka topic orders.out.')
        self.assertEqual([t['status'] for t in result['generatedRuleTests']],['passed']*3)
        self.assertEqual(result['verification']['issues'],['Publication / Kafka-Publish-Message needs KAFKA connection settings'])
        p = Project.model_validate(dict(result['project'], id='checked'))
        router=p.tasks[0]
        resources={r.id:r for r in p.resources}
        async def verify():
            runtime=WorkflowRuntime()
            original=runtime.execute
            writes=[]
            async def capture(step,ctx):
                if step.type=='kafka':
                    writes.append(runtime.resolve_activity_config(step,ctx)['message'])
                    return {'published':True}
                return await original(step,ctx)
            with patch.object(runtime,'execute',side_effect=capture):
                for debug in (False,True):
                    for values,code in [({},200),({'lineCount':1},422),({'total':'0.33'},422)]:
                        writes.clear()
                        event={'body':dict(self.data,**values)}
                        if debug:
                            manager=DebugManager(runtime)
                            sid=manager.start(p,router.id,event,resources,{},[],test_mode=True)['sessionId']
                            try:
                                view=await manager.action(sid,'continue')
                                self.assertEqual(view['status'],'completed',view.get('logs'))
                                output=view['output']
                            finally:
                                await manager.stop(sid)
                        else:
                            run=await runtime.run(router,event,resources=resources,project=p)
                            self.assertEqual(run.status,'completed',run.logs[-3:])
                            output=run.output
                        self.assertEqual(output['statusCode'],code,output)
                        self.assertEqual(writes,[self.data] if code==200 else [])
        asyncio.run(verify())

    def test_engine_archive(self):
        p=Project.model_validate(dict(self.design()['project'],id='batch'))
        archive=build_deployment_archive(p,'on-prem',['qa'],None,'python-engine',None)[0]
        with tempfile.TemporaryDirectory() as directory, zipfile.ZipFile(io.BytesIO(archive)) as package:
            package.extractall(directory)
            for count,expected in [(2,200),(3,422)]:
                command=[sys.executable,'-I','-c',
                    'import sys;sys.path.insert(0,".");import runpy;runpy.run_module("application.main",run_name="__main__")',
                    '--task',p.tasks[0].id,'--environment','qa','--input',json.dumps({'body':dict(self.data,lineCount=count)})]
                run=subprocess.run(command,cwd=directory,capture_output=True,text=True,timeout=60)
                self.assertEqual(run.returncode,0,run.stderr[-700:])
                self.assertEqual(json.loads(run.stdout)['statusCode'],expected)

    def test_incorrect_collection(self):
        with self.assertRaisesRegex(ValueError,'missing or ambiguous'):
            self.design(self.prompt.replace('lines.amount','lines.missing'))

    def test_auto_inference_uses_schema_and_requires_unambiguous_fields(self):
        prompt = 'Host POST /shipments using an HTTP Listener. Parse JSON. Reconcile batch totals.'
        document = {'Shipment':{'record_count':2,'grandTotal':3,'packages':[{'netAmount':1},{'netAmount':2}]}}
        result = self.design(prompt, document)
        self.assertEqual([row['status'] for row in result['generatedRuleTests']],['passed']*3)
        check = next(a['config'] for t in result['project']['tasks'] for a in t['activities']
                     if a['config'].get('operation')=='control_totals')
        self.assertEqual(check['amountPath'],'netAmount')
        self.assertEqual(check['inputMappings']['expectedCount'],'${input.request.Shipment.record_count}')
        document['Shipment']['totalAmount']=4
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            self.design(prompt,document)

    def test_active_filter_precedes_totals(self):
        result = self.design(self.prompt+'\nSkip if country is MX.',dict(self.data,country='US'))
        rows = result['generatedRuleTests']
        self.assertEqual([row['outcome'] for row in rows], ['accepted','validation-failed','validation-failed','filtered'])
        self.assertTrue(all(row['status']=='passed' for row in rows))

