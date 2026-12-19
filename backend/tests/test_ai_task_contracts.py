"""Generated call interfaces must agree with the documents sent over the wire."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.ai_build_service import build_design
from app.debugger import DebugManager
from app.main import build_deployment_archive
from app.models import AIBuildRequest, Project
from app.runtime import WorkflowRuntime
from backend.tests.test_ai_automation import serve, generate
from backend.tests.test_ai_build_assets import workbook
from backend.tests.test_ai_request_filters import asset


PROMPT = """Receive JSON from Kafka topic orders.in.
Customer: GET https://127.0.0.1:PORT/customers/{customerId}
Customer returns JSON {"profile":{"id":12,"addresses":[{"zip":"sample"}]},"privateInfo":"hidden"}
Notify: POST https://127.0.0.1:PORT/notify
Pass Customer.profile to Notify as input.
POST https://127.0.0.1:PORT/out"""
DATA = {'customerId':2,'secretOther':'x','orderId':'abc'}


class IntermediateContracts(unittest.TestCase):
    def build(self, port, prompt=PROMPT):
        files=[asset('source.json',json.dumps(DATA).encode()),asset('target.json',b'{"publishedId":"A"}'),
               asset('map.xlsx',workbook('orderId','publishedId','uppercase'))]
        with patch.dict(os.environ, {'OPENAI_API_KEY':''}):
            return asyncio.run(build_design(AIBuildRequest(scope='project',router_framework=True,
                requirement=prompt.replace('PORT',str(port)),design_assets=files)))

    def test_body_and_publication_in_run_debug_and_archive(self):
        profile = {'id':34,'addresses':[{'zip':'A'},{'zip':'B'}]}
        calls = []
        def respond(path, headers, body):
            if path.startswith('/customers/'):
                return 200, {'profile':profile,'privateInfo':'omit'}
            return 200, {'ok':True}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            server = serve(root,calls,respond)
            try:
                draft = self.build(server.server_port)
                self.assertEqual(draft['verification']['passed'],draft['verification']['total'])
                p = Project.model_validate({**draft['project'],'id':'contracts'})
                tasks = {task.name:task for task in p.tasks}
                self.assertEqual(list(tasks['Enrichment'].input_schema['properties']),['customerId'])
                notify = tasks['Notify']
                self.assertEqual(notify.activities[0].config['outputSchema'], notify.input_schema)
                self.assertNotIn('outputSchemaId',notify.activities[0].config)
                self.assertEqual(list(notify.input_schema['properties']),['profile'])
                self.assertEqual(notify.input_schema['properties']['profile']['properties']['addresses']['type'],'array')
                for r in p.resources:
                    if r.type=='http':
                        r.config['certificateAuthorityFile']=str(root/'cert.pem')
                    if r.type=='kafka':
                        r.config['mode']='memory'
                async def verify():
                    runtime=WorkflowRuntime()
                    resources={r.id:r for r in p.resources}
                    props={v.key:v.value for v in p.properties['qa']}
                    router=p.tasks[0]
                    def event():
                        return {'messages':[{'data':json.dumps(DATA)}],
                                'ackId':runtime.register_acknowledgement('kafka','test')}
                    result=await runtime.run(router,{},resources,props,project=p,environment='qa',
                                             entry_activity_id=router.activities[0].id,event_output=event())
                    self.assertEqual(result.status,'completed',result.logs[-3:])
                    self.assertEqual(result.task_outputs[notify.id]['input'],{'profile':profile})
                    self.assertEqual(result.task_outputs[tasks['Customer'].id]['input'],{'customerId':2})
                    debugger=DebugManager(runtime)
                    sid=debugger.start(p,router.id,{},resources,props,[],environment='qa',pause_on_error=False)['sessionId']
                    try:
                        view=await debugger.trigger_event(sid,event())
                        self.assertEqual(view['status'],'listening',str(view.get('logs'))[-500:])
                    finally:
                        await debugger.stop(sid)
                asyncio.run(verify())
                archive=root/'test.pympkg'
                archive.write_bytes(build_deployment_archive(p,'on-prem',['qa'],None,'python-engine',set())[0])
                script="""
import sys,asyncio
sys.path.insert(0,sys.argv[1])
from application.main import RUNTIME, prepare
p=prepare('qa')
task=p.tasks[0]
event={'messages':[{'data':sys.argv[2]}],'ackId':RUNTIME.register_acknowledgement('kafka','test')}
result=asyncio.run(RUNTIME.run(task,{}, {r.id:r for r in p.resources},{v.key:v.value for v in p.properties['qa']},
    project=p,environment='qa',entry_activity_id=task.activities[0].id,event_output=event))
assert result.status=='completed',result.logs[-3:]
"""
                proc=subprocess.run([sys.executable,'-I','-c',script,str(archive),json.dumps(DATA)],
                                    cwd=root,capture_output=True,text=True,timeout=60)
                self.assertEqual(proc.returncode,0,proc.stderr[-500:])
                self.assertEqual([path for path,_,_ in calls],['/customers/2','/notify','/out']*3)
                self.assertEqual([json.loads(data) for path,_,data in calls if path=='/notify'],[profile]*3)
                self.assertEqual([json.loads(data) for path,_,data in calls if path=='/out'],[{'publishedId':'ABC'}]*3)
            finally:
                server.shutdown()
                server.server_close()

    def test_unknown_field(self):
        with self.assertRaisesRegex(ValueError,'does not contain'):
            self.build(8801,PROMPT.replace('Pass Customer.profile','Pass Customer.missing'))

    def test_xml_subtree_and_following_post_result(self):
        schema = b"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:element name="Purchase"><xs:complexType><xs:sequence>
            <xs:element name="customer"><xs:complexType><xs:sequence>
              <xs:element name="id" type="xs:string"/>
              <xs:element name="tags" type="xs:string" maxOccurs="unbounded"/>
            </xs:sequence></xs:complexType></xs:element>
            <xs:element name="other" type="xs:string"/>
          </xs:sequence></xs:complexType></xs:element></xs:schema>"""
        prompt = """Receive XML from Kafka topic orders.in.
Match: POST https://integration.example.org/match
Pass request.customer to Match as input.
Match returns JSON {"details":{"postal":"A"}}
Notify: POST https://integration.example.org/notify
Pass Match.details to Notify as input.
POST https://integration.example.org/out"""
        with patch.dict(os.environ, {'OPENAI_API_KEY':''}):
            result = asyncio.run(build_design(AIBuildRequest(scope='project',router_framework=True,
                requirement=prompt,design_assets=[asset('source.xsd',schema)])))
        project = Project.model_validate(dict(result['project'],id='test-xml-chain'))
        runtime = WorkflowRuntime()
        execute = runtime.execute
        bodies = []
        async def capture(step,ctx):
            if step.type=='http':
                bodies.append(runtime.resolve_activity_config(step,ctx)['body'])
                return {'details':{'postal':'M5V'}}
            return await execute(step,ctx)
        xml = '<Purchase><customer><id>Z</id><tags>A</tags><tags>B</tags></customer><other>private</other></Purchase>'
        event = {'messages':[{'data':xml}], 'ackId':runtime.register_acknowledgement('kafka','fixture')}
        router = project.tasks[0]
        with patch.object(runtime,'execute',side_effect=capture):
            run = asyncio.run(runtime.run(router,{},resources={r.id:r for r in project.resources},
                              project=project,entry_activity_id=router.activities[0].id,event_output=event))
        self.assertEqual(run.status,'completed',run.logs[-3:])
        self.assertEqual(bodies[0],{'id':'Z','tags':['A','B']})
        self.assertEqual(bodies[1],{'postal':'M5V'})
        self.assertEqual(bodies[2]['Purchase']['other'],'private')

    def test_parallel_projection_and_downstream_results(self):
        from backend.tests.test_ai_advanced import WAVES
        draft = generate(WAVES)
        tasks = {t['name']:t for t in draft['project']['tasks']}
        for name, field in [('GetQuote','qty'), ('GetTax','state')]:
            task = tasks[name]
            self.assertEqual(list(task['input_schema']['properties']),[field])
            self.assertEqual(task['activities'][0]['config']['outputSchema'],task['input_schema'])
        self.assertIn('AI Intermediate contracts',draft['project']['test_suites'])
        self.assertEqual(draft['verification']['passed'],draft['verification']['total'])

    def test_missing_body_does_not_send_request(self):
        project=Project.model_validate(dict(self.build(8801)['project'],id='missing-body'))
        task=next(t for t in project.tasks if t.name=='Notify')
        with patch('app.runtime.http_request') as sender:
            result=asyncio.run(WorkflowRuntime().run(task,{},resources={r.id:r for r in project.resources},project=project))
        self.assertEqual(result.status,'failed')
        self.assertIn('intermediate request body',str(result.logs))
        sender.assert_not_called()

    def test_nested_custom_call_chain(self):
        from app.ai_task_contracts import infer_custom_inputs
        def task(name,child=None,bindings=None):
            steps=[dict(id='Start',type='start',config={})]
            if child:
                steps.append(dict(id='Call',type='call_task',config=dict(taskId=child,inputMappings=bindings)))
            return dict(id=name,name=name,activities=steps,input_schema={},transitions=[])
        parent=task('Parent','Child',{'shipTo':'${input.order.address}'})
        address={'type':'object','properties':{'zip':{'type':'string'}}}
        parent['input_schema']={'type':'object','properties':{'order':{'type':'object','properties':{'address':address}}}}
        child=task('Child','Grandchild',{'postcode':'${input.shipTo.zip}'})
        grandchild=task('Grandchild')
        infer_custom_inputs({'project':{'tasks':[grandchild,child,parent]}})
        self.assertEqual(child['input_schema']['properties'],{'shipTo':address})
        self.assertEqual(grandchild['input_schema']['properties'],{'postcode':{'type':'string'}})

