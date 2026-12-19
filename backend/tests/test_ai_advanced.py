"""Exercise generated SQL, custom sessions and parallel lookups with real local dependencies."""
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from app.ai_query_plan import query_plan
from app.ai_build_service import build_design
from app.models import AIBuildRequest
from app.jdbc import metadata
from app.http_transport import authentication_script
from app.debugger import DebugManager
from app.models import Project
from app.runtime import WorkflowRuntime
from backend.tests.test_ai_automation import serve, generate

PROMPT = """Receive JSON from Kafka topic orders.in.
GetQuote: GET https://127.0.0.1:PORT/quote/{quantity}/{request.customerId}
Use checkInventory.rows.0.qty as GetQuote.quantity.
FetchCustomer: GET https://127.0.0.1:PORT/customers/{customerId}
CheckInventory: Find inventory.sku, total of inventory.qty as qty from inventory join sites on inventory.site_id equals sites.id where inventory.sku equals request.sku and sites.region equals request.region group by inventory.sku order by qty descending limit 5
Run FetchCustomer and CheckInventory in parallel.
Custom authentication: POST https://127.0.0.1:PORT/login with JSON fields user and password, token from data.session, expiry from data.ttl, send in X-Session for FetchCustomer.
Automatically recover transient read errors.
ReserveStock: POST https://127.0.0.1:PORT/reserve/{enrichment.CheckInventory.rows.0.qty}
Notify: POST https://127.0.0.1:PORT/notify
If ${enrichment.CheckInventory.rows.0.qty} > 5 call ReserveStock otherwise call Notify.
POST https://127.0.0.1:PORT/orders"""
ORDER = {'customerId': 18, 'sku': 'A', 'region': 'west'}
WAVES = """Receive JSON from Kafka topic orders.in.
GetQuote: GET https://integration.example.org/quote/{enrichment.Inventory.qty}
GetTax: GET https://integration.example.org/tax/{enrichment.Customer.state}
Customer: GET https://integration.example.org/customers/{customerId}
Inventory: GET https://integration.example.org/inventory/{sku}
Automatically parallelize independent lookups with concurrency 2.
On Customer HTTP 404 return JSON {"state":"AZ"}
POST https://integration.example.org/orders"""


def fixture(root, calls, seen):
    def respond(path, headers, body):
        seen.append(headers.get('X-Session'))
        if path == '/login':
            if json.loads(body) != {'user':'fixture','password':'synthetic'}:
                return 403, {}
            count = sum(row[0]=='/login' for row in calls)
            return 200, {'data':{'alternate':'  Session session-'+str(count)+'  ','ttl':600}}
        if path.startswith('/customers/'):
            n = sum(row[0]==path for row in calls)
            if n == 1:
                return 401, {}
            if n == 2:
                return 503, {}
            if headers.get('X-Session') != 'session-2':
                return 403, {}
        return 200, {'ok':True}
    return serve(root,calls,respond)


def prepare(root, port):
    db=root/'inventory.db'
    connection=sqlite3.connect(db)
    with connection:
        connection.executescript("""
            CREATE TABLE sites(id integer,region text);
            CREATE TABLE inventory(sku text, site_id integer, qty integer);
            INSERT INTO sites VALUES (1,'west'),(2,'east');
            INSERT INTO inventory VALUES ('A',1,3),('A',1,4),('A',2,1);
        """)
    connection.close()
    schema = metadata({'driver':'sqlite','url':str(db)})
    tables = {t['name']:[c['name'] for c in t['columns']] for t in schema['tables']}
    prompt = PROMPT.replace('PORT',str(port)).replace('inventory.site_id','inventory.siteId').replace(
        'total of inventory.qty as qty','total of inventory.qty as qty, rank by inventory.sku as ranking')
    prompt += '\nAuthentication script: fallback data.alternate | trim | remove-prefix Session'
    with patch.dict(os.environ, {'OPENAI_API_KEY':''}):
        draft = asyncio.run(build_design(AIBuildRequest(scope='project',requirement=prompt,database_tables=tables)))
    assert draft['databaseBindings']==['ai-step-CheckInventory']
    assert any('siteId to site_id' in s for s in draft['verification']['adjustments'])
    project=Project.model_validate({**draft['project'],'id':'advanced-qa'})
    for resource in project.resources:
        if resource.type=='http':
            resource.config['certificateAuthorityFile']=str(root/'cert.pem')
        if resource.type=='kafka':
            resource.config['mode']='memory'
        if resource.type=='jdbc':
            resource.config.update(driver='sqlite',url=str(db))
    return project,draft


class AdvancedAutomationTests(unittest.TestCase):
    def test_transformed_target_at_publication_and_on_wire(self):
        from backend.tests.test_ai_request_filters import asset
        from backend.tests.test_ai_build_assets import workbook
        from app.main import build_deployment_archive

        received = []
        def response(path, headers, body):
            received.append((headers.get('Content-Type','').split(';')[0],body))
            return 200, {'ok':True}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{'OPENAI_API_KEY':''}):
            root = Path(folder)
            server = serve(root,[],response)
            try:
                for ext, field, target in [('json','orderId',b'{"orderId":"A"}'),
                                           ('xml','result.orderId',b'<result><orderId>A</orderId></result>')]:
                    received.clear()
                    files = [asset('source.json',b'{"id":"A"}'),asset('target.'+ext,target),
                             asset('mapping.xlsx',workbook('id',field))]
                    prompt = f'Receive JSON from Kafka topic orders.in.\nPOST https://127.0.0.1:{server.server_port}/orders'
                    draft = asyncio.run(build_design(AIBuildRequest(scope='project',router_framework=True,
                                                                   requirement=prompt,design_assets=files)))
                    p = Project.model_validate({**draft['project'],'id':'publication-'+ext})
                    resources = {r.id:r for r in p.resources}
                    for r in p.resources:
                        if r.type=='http':
                            r.config['certificateAuthorityFile']=str(root/'cert.pem')
                        if r.type=='kafka':
                            r.config['mode']='memory'
                    router = p.tasks[0]
                    publication = next(t for t in p.tasks if t.name=='Publication')
                    props = {v.key:v.value for v in p.properties['qa']}
                    async def run():
                        runtime = WorkflowRuntime()
                        def event():
                            return {'messages':[{'data':'{"id":"ORD42"}'}],
                                    'ackId':runtime.register_acknowledgement('kafka','fixture')}
                        result = await runtime.run(router,{},resources,props,project=p,environment='qa',
                            entry_activity_id=router.activities[0].id,event_output=event())
                        self.assertEqual(result.status,'completed',result.logs)
                        trace = result.task_outputs[publication.id]
                        expected = {'orderId':'ORD42'}
                        if ext=='xml':
                            expected = {'result':expected}
                        self.assertNotIn('request',trace['input'])
                        self.assertEqual(trace['input'] if ext == 'xml' else trace['input']['value'],expected)
                        self.assertEqual(trace['activities'][publication.activities[0].id]['output'],expected)
                        debugger = DebugManager(runtime)
                        session = debugger.start(p,router.id,{},resources,props,[],environment='qa',pause_on_error=False)['sessionId']
                        try:
                            view = await debugger.trigger_event(session,event())
                            self.assertEqual(view['status'],'listening')
                        finally:
                            await debugger.stop(session)
                    asyncio.run(run())
                    archive = root/(ext+'.pympkg')
                    archive.write_bytes(build_deployment_archive(p,'on-prem',['qa'],None,'python-engine',set())[0])
                    script = """
import sys,asyncio
sys.path.insert(0,sys.argv[1])
from application.main import RUNTIME,prepare
p=prepare('qa')
t=p.tasks[0]
event={'messages':[{'data':'{"id":"ORD42"}'}],'ackId':RUNTIME.register_acknowledgement('kafka','test')}
r=asyncio.run(RUNTIME.run(t,{}, {v.id:v for v in p.resources},{v.key:v.value for v in p.properties['qa']},
    project=p,environment='qa',entry_activity_id=t.activities[0].id,event_output=event))
assert r.status=='completed',r.status
"""
                    result = subprocess.run([sys.executable,'-I','-c',script,str(archive)],cwd=root,timeout=45,
                        env=dict(os.environ,MINA_SECRET_FILE='',MINA_SECRET_VALUES=''),capture_output=True,text=True)
                    self.assertEqual(result.returncode,0,result.stderr[-500:])
                    self.assertEqual(len(received),3)
                    for media,body in received:
                        self.assertEqual(media,'application/'+ext)
                        if ext=='json':
                            self.assertEqual(json.loads(body),{'orderId':'ORD42'})
                        else:
                            self.assertEqual(body,b'<result><orderId>ORD42</orderId></result>')
            finally:
                server.shutdown()
                server.server_close()

    def test_router_parses_once_and_forwards_typed_documents(self):
        from backend.tests.test_ai_request_filters import asset, RequestFilters
        from app.main import build_deployment_archive
        document = {'orders':{'orderitem':[{'qty':4},{'qty':0}]}}
        xml = '<orders><orderitem><qty>4</qty></orderitem><orderitem><qty>0</qty></orderitem></orders>'
        for kind, body, source in [('XML',xml,asset('orders.xsd',RequestFilters.xsd)),
                                   ('JSON',json.dumps(document),asset('orders.json',json.dumps(document).encode()))]:
            prompt = f'Receive {kind} from Kafka topic orders.in. Send to Kafka topic orders.out.'
            for attached in (False,True):
                with self.subTest(kind=kind,attached=attached),patch.dict(os.environ,{'OPENAI_API_KEY':''}):
                    request = AIBuildRequest(scope='project',requirement=prompt,router_framework=True,
                        design_assets=[source] if attached else [])
                    draft = asyncio.run(build_design(request))
                    project = Project.model_validate({**draft['project'],'id':'typed-request'})
                    expected = document if attached or kind=='JSON' else {'orders':{'orderitem':[{'qty':'4'},{'qty':'0'}]}}
                    for resource in project.resources:
                        resource.config['mode']='memory'
                    router = project.tasks[0]
                    self.assertEqual([(t.name,a.type) for t in project.tasks for a in t.activities
                                      if a.config.get('operation')=='parse'],[('Router',kind.lower())])
                    for t in project.tasks[1:]:
                        direct = attached and kind == 'XML'
                        shape = t.input_schema if direct else t.input_schema['properties']['value' if t.name=='Publication' else 'request']
                        self.assertEqual(shape['type'],'object')
                        if attached:
                            self.assertIn('orders',shape['properties'])
                            self.assertTrue(t.activities[0].config['outputSchemaId'])
                    runtime = WorkflowRuntime()
                    props = {v.key:v.value for v in project.properties['qa']}
                    resources = {r.id:r for r in project.resources}
                    def event():
                        return {'messages':[{'data':body}],'ackId':runtime.register_acknowledgement('kafka','fixture')}
                    async def exercise():
                        result = await runtime.run(router,{},resources,props,project=project,environment='qa',
                            entry_activity_id=router.activities[0].id,event_output=event())
                        self.assertEqual(result.status,'completed',result.logs[-2:])
                        for task in project.tasks[1:]:
                            trace = result.task_outputs[task.id]
                            if direct:
                                self.assertEqual(trace['input']['orders'],expected['orders'],task.name)
                                self.assertNotIn('request', trace['input'])
                            else:
                                self.assertEqual(trace['input']['value' if task.name=='Publication' else 'request'],expected,task.name)
                            self.assertEqual(trace['activities'][task.activities[0].id]['output'],expected,task.name)
                        if not attached:
                            return
                        debugger = DebugManager(runtime)
                        session = debugger.start(project,router.id,{},resources,props,[],environment='qa',pause_on_error=False)['sessionId']
                        try:
                            view = await debugger.trigger_event(session,event())
                            self.assertEqual(view['status'],'listening',str(view.get('logs'))[-500:])
                        finally:
                            await debugger.stop(session)
                    asyncio.run(exercise())
                    if not attached:
                        continue
                    with tempfile.TemporaryDirectory() as folder:
                        path = Path(folder)/'typed.pympkg'
                        path.write_bytes(build_deployment_archive(project,'on-prem',['qa'],None,'python-engine',set())[0])
                        script = """
import sys,json,asyncio
sys.path.insert(0,sys.argv[1])
from application.main import RUNTIME,prepare
p=prepare('qa')
t=p.tasks[0]
event={'messages':[{'data':sys.argv[2]}],'ackId':RUNTIME.register_acknowledgement('kafka','test')}
r=asyncio.run(RUNTIME.run(t,{}, {v.id:v for v in p.resources},{v.key:v.value for v in p.properties['qa']},
    project=p,environment='qa',entry_activity_id=t.activities[0].id,event_output=event))
assert r.status=='completed', r.status
for task in p.tasks[1:]:
    data=r.task_outputs[task.id]['input']
    if sys.argv[2].startswith('<'):
        assert data['orders']==json.loads(sys.argv[3])['orders'],task.name
    else:
        assert data['value' if task.name=='Publication' else 'request']==json.loads(sys.argv[3]),task.name
"""
                        result=subprocess.run([sys.executable,'-I','-c',script,str(path),body,json.dumps(expected)],
                            cwd=folder,timeout=45,env=dict(os.environ,MINA_SECRET_FILE='',MINA_SECRET_VALUES=''),
                            capture_output=True,text=True)
                        self.assertEqual(result.returncode,0,result.stderr[-500:])

    def test_automatic_scheduling_and_scoped_fallback(self):
        from app.main import build_deployment_archive
        calls = []
        def respond(path, headers, body):
            if path.startswith('/customers/'):
                return (404 if path.endswith('/18') else 403), {}
            return 200, {'qty':7} if path.startswith('/inventory/') else {'ok':True}

        def check_delivery():
            paths = [row[0] for row in calls]
            self.assertCountEqual(paths[:2],['/customers/18','/inventory/A'])
            self.assertCountEqual(paths[2:4],['/quote/7','/tax/AZ'])
            self.assertEqual(paths[4:],['/orders'])
            calls.clear()

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            server = serve(root,calls,respond)
            try:
                draft = generate(WAVES.replace('integration.example.org',f'127.0.0.1:{server.server_port}'))
                project = Project.model_validate({**draft['project'],'id':'waves'})
                self.assertIn('AI Lookup recovery',project.test_suites)
                self.assertIn('AI Parallel checks-2',project.test_suites)
                self.assertEqual(draft['verification']['passed'],draft['verification']['total'])
                resources = {r.id:r for r in project.resources}
                for r in resources.values():
                    if r.type=='http':
                        r.config['certificateAuthorityFile']=str(root/'cert.pem')
                    if r.type=='kafka':
                        r.config['mode']='memory'
                router=project.tasks[0]
                props={p.key:p.value for p in project.properties['qa']}
                async def exercise():
                    runtime=WorkflowRuntime()
                    def event(customer):
                        return {'messages':[{'data':json.dumps({**ORDER,'customerId':customer})}],
                                'ackId':runtime.register_acknowledgement('kafka','fixture')}
                    for customer,status in ((18,'completed'),(19,'failed')):
                        result=await runtime.run(router,{},resources,props,project=project,environment='qa',
                            entry_activity_id=router.activities[0].id,event_output=event(customer))
                        self.assertEqual(result.status,status)
                        if customer==18:
                            check_delivery()
                        else:
                            self.assertCountEqual([c[0] for c in calls],['/customers/19','/inventory/A'])
                            calls.clear()
                    debugger=DebugManager(runtime)
                    session=debugger.start(project,router.id,{},resources,props,[],environment='qa',pause_on_error=False)['sessionId']
                    try:
                        view=await debugger.trigger_event(session,event(18))
                        self.assertEqual(view['status'],'listening')
                        check_delivery()
                    finally:
                        await debugger.stop(session)
                asyncio.run(exercise())
                archive=root/'waves.pympkg'
                archive.write_bytes(build_deployment_archive(project,'on-prem',['qa'],None,'python-engine',set())[0])
                script="""
import sys,asyncio,json
sys.path.insert(0,sys.argv[1])
from application.main import RUNTIME,prepare
p=prepare('qa')
t=p.tasks[0]
event={'messages':[{'data':json.dumps({'customerId':18,'sku':'A'})}],
       'ackId':RUNTIME.register_acknowledgement('kafka','test')}
r=asyncio.run(RUNTIME.run(t,{}, {v.id:v for v in p.resources},{v.key:v.value for v in p.properties['qa']},
    project=p,environment='qa',entry_activity_id=t.activities[0].id,event_output=event))
assert r.status=='completed', r.status
"""
                result=subprocess.run([sys.executable,'-I','-c',script,str(archive)],cwd=root,timeout=45,
                                      env=dict(os.environ,MINA_SECRET_FILE='',MINA_SECRET_VALUES=''),
                                      capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr[-500:])
                check_delivery()
            finally:
                server.shutdown()
                server.server_close()

    def test_manual_waves_and_unsafe_recovery(self):
        manual = WAVES.replace('Automatically parallelize independent lookups with concurrency 2.',
                               'Run customer and Inventory in parallel.\nRun GetQuote and GetTax in parallel.')
        draft = generate(manual.replace('{"state":"AZ"}','{"State":"AZ"}').replace('GetQuote and','get_quote and'))
        self.assertIn('AI Parallel checks-2', draft['project']['test_suites'])
        self.assertIn('Added state from State',str(draft['verification']['adjustments']))
        self.assertEqual(draft['verification']['passed'],draft['verification']['total'])
        with self.assertRaisesRegex(ValueError,'downstream field state'):
            generate(WAVES.replace('{"state":"AZ"}','{"region":"AZ"}'))
        for prompt in (WAVES.replace('HTTP 404','HTTP 401'),WAVES.replace('Customer: GET','Customer: POST'),
                       WAVES.replace('Customer HTTP','Unknown HTTP'), WAVES+'\nRun Customer and Inventory in parallel.'):
            with self.assertRaises(ValueError):
                generate(prompt)

    def test_dependent_queries(self):
        draft = generate("""Receive JSON from Kafka topic orders.in.
Prices: Find price from prices where sku equals request.product and retired is null or sku equals request.fallback
Items: Find sku from items where id equals request.id
Use Items.rows.0.sku as Prices.product.
POST https://example.org/orders""")
        project = Project.model_validate({**draft['project'],'id':'qa'})
        self.assertIn('AI Lookup dependencies',project.test_suites)
        self.assertEqual(draft['verification']['passed'],draft['verification']['total'])
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder)/'prices.db'
            connection = sqlite3.connect(db)
            try:
                connection.executescript("""
                    CREATE TABLE items(id,sku);
                    CREATE TABLE prices(sku,price,retired);
                    INSERT INTO items VALUES(1,'A');
                    INSERT INTO prices VALUES('A',10,NULL),('A',11,1),('B',8,1);
                """)
            finally:
                connection.close()
            for r in project.resources:
                if r.type=='jdbc':
                    r.config.update(driver='sqlite',url=str(db))
            task = next(t for t in project.tasks if t.name=='Enrichment')
            result = asyncio.run(WorkflowRuntime().run(task,{'request':{'id':1,'fallback':'B'}},
                                 {r.id:r for r in project.resources},project=project))
            self.assertEqual(result.status,'completed')
            prices = result.task_outputs[task.id]['output']['data']['Prices']['rows']
            self.assertEqual(sorted(row['price'] for row in prices),[8,10])

    def test_reject_dependency_errors(self):
        base = """Receive JSON from Kafka topic orders.in.
First: GET https://example.org/a/{id}
Second: GET https://example.org/b/{id}
Use Second.id as First.id.
POST https://example.org/orders"""
        for extra, message in [('Use First.id as Second.id.', 'Circular'),
                               ('Run First and Second in parallel.', 'same parallel'),
                               ('Use Second.name as First.id.', 'one declared'),
                               ('Use Missing.value as Second.id.', 'Unknown lookup')]:
            with self.subTest(extra=extra),self.assertRaisesRegex(ValueError,message):
                generate(base+'\n'+extra)
        with self.assertRaisesRegex(ValueError,'move a write'):
            generate(base.replace('Second: GET','Write: POST https://example.org/a\nSecond: GET'))
        with self.assertRaises(ValueError):
            query_plan('delete from orders where id equals request.id or retired is null')

    def test_script_and_schema_guards(self):
        for script in ['exec arbitrary','read file','prefix Bad/header','trim|'*12+'trim']:
            with self.assertRaises(ValueError):
                authentication_script(script)
        self.assertEqual(authentication_script('base64 | decode-base64 | json session | urlencode',
                                               '{"session":"a/b"}',{}),'a%2Fb')
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            query_plan('Find userId from people',{'people':['user_id','user__id']})
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            query_plan('Find id from a join b on a.id equals b.id',{'a':['id'],'b':['id']})
        with self.assertRaisesRegex(ValueError,'Unknown'):
            query_plan('Find missing from people',{'people':['name']})
        tables = {'orders':['amount','discount','customer_id']}
        _, sql = query_plan('Find distinct customerId, if amount greater than request.minimum then discount else amount as price, '
                            'row number by amount descending per customerId as rowNum from orders order by rowNum',tables)
        db = sqlite3.connect(':memory:')
        try:
            db.executescript('CREATE TABLE orders(amount,discount,customer_id); INSERT INTO orders VALUES(5,3,1),(10,7,1);')
            self.assertEqual(db.execute(sql,{'minimum':6}).fetchall(),[(1,7,1),(1,5,2)])
            fixes = []
            _, summary = query_plan('Find customerId, total of amount as spend from orders having spend greater than request.floor',
                                    tables,fixes)
            self.assertIn('GROUP BY customer_id HAVING SUM(amount)',summary)
            self.assertEqual(db.execute(summary,{'floor':12}).fetchall(),[(1,15)])
            self.assertTrue(any('GROUP BY' in f for f in fixes))
        finally:
            db.close()

    def test_engine_archive_preserves_custom_login_fields(self):
        from app.main import build_deployment_archive

        script = """
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
from application.main import RUNTIME, prepare
p = prepare('qa')
router = p.tasks[0]
async def exercise():
    for region in ['west', 'east']:
        order = {'customerId':18, 'sku':'A', 'region':region}
        event = {'messages':[{'data':json.dumps(order)}],
                 'ackId':RUNTIME.register_acknowledgement('kafka','fixture')}
        result = await RUNTIME.run(router, {}, {r.id:r for r in p.resources},
            {v.key:v.value for v in p.properties['qa']}, project=p, environment='qa',
            entry_activity_id=router.activities[0].id, event_output=event)
        assert result.status == 'completed', result.status
asyncio.run(exercise())
"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            calls, seen = [], []
            server = fixture(root, calls, seen)
            try:
                project, _ = prepare(root, server.server_port)
                archive = root/'flow.pympkg'
                archive.write_bytes(build_deployment_archive(project,'on-prem',['qa'],None,'python-engine',set())[0])
                with zipfile.ZipFile(archive) as package:
                    package.extractall(root/'extracted')
                credentials = {'integration.auth.clientId':'fixture','integration.auth.clientSecret':'synthetic'}
                env = dict(os.environ, MINA_SECRET_VALUES=json.dumps(credentials), MINA_SECRET_FILE='')
                for source in (archive, root/'extracted'):
                    calls.clear()
                    seen.clear()
                    result = subprocess.run([sys.executable,'-I','-c',script,str(source)], env=env,
                                            cwd=root, timeout=45, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr[-800:])
                    self.assertEqual([row[0] for row in calls], ['/login','/customers/18','/login',
                        '/customers/18','/customers/18','/quote/7/18','/reserve/7','/orders','/customers/18','/quote/1/18','/notify','/orders'])
                    self.assertEqual(seen,[None,'session-1',None,'session-2','session-2',None,None,None,'session-2',None,None,None])
            finally:
                server.shutdown()
                server.server_close()

    def test_named_writes_and_http_delete(self):
        draft = generate("""Receive JSON from Kafka topic orders.in.
SaveOrder: Insert into orders fields id, amount
SetAmount: Update orders set amount equals request.amount where id equals request.id
Lookup: WITH recent AS (SELECT id, amount FROM orders WHERE id = :id) SELECT amount FROM recent
RemoveOrder: Delete from orders where id equals request.id
Purge: DELETE https://integration.example.org/items/{id}
POST https://integration.example.org/orders""")
        project = Project.model_validate({**draft['project'], 'id':'write-qa'})
        tasks = {t.name:t for t in project.tasks}
        purge = tasks['Purge'].activities[1]
        self.assertEqual((purge.type, purge.config['method']), ('http', 'DELETE'))
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder)/'orders.db'
            connection = sqlite3.connect(db)
            try:
                connection.executescript('CREATE TABLE orders(id integer,amount integer); INSERT INTO orders VALUES(9,40);')
                resources = {r.id:r for r in project.resources}
                for r in resources.values():
                    if r.type=='jdbc':
                        r.config.update(driver='sqlite',url=str(db))
                async def exercise():
                    runtime = WorkflowRuntime()
                    for name, amount in [('SaveOrder',2),('SetAmount',4),('Lookup',4),('RemoveOrder',None)]:
                        payload = {'request':{'id':1,'amount':amount}}
                        run = await runtime.run(tasks[name],payload,resources,project=project)
                        self.assertEqual(run.status,'completed',name)
                        rows = connection.execute('SELECT * FROM orders ORDER BY id').fetchall()
                        self.assertEqual(rows, ([(1,amount)] if amount else []) + [(9,40)])
                asyncio.run(exercise())
            finally:
                connection.close()

    def test_parallel_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            calls,seen=[],[]
            server=fixture(root,calls,seen)
            try:
                project,draft=prepare(root,server.server_port)
                self.assertIn('AI Parallel checks',project.test_suites)
                self.assertEqual(draft['verification']['passed'],draft['verification']['total'],draft['verification'])
                task=project.tasks[0]
                resources={r.id:r for r in project.resources}
                properties={v.key:v.value for v in project.properties['qa']}
                properties.update({'integration.auth.clientId':'fixture','integration.auth.clientSecret':'synthetic'})
                async def run():
                    runtime=WorkflowRuntime()
                    original=runtime.execute
                    started=set()
                    gate=asyncio.Event()
                    async def observe(a,ctx):
                        if a.id in ('Request-FetchCustomer','Query-CheckInventory'):
                            started.add(a.id)
                            if len(started)==2:
                                gate.set()
                            await asyncio.wait_for(gate.wait(),3)
                        return await original(a,ctx)
                    def event(region):
                        return {'messages':[{'data':json.dumps({**ORDER,'region':region})}],
                                'ackId':runtime.register_acknowledgement('kafka','fixture')}
                    with patch.object(runtime,'execute',side_effect=observe):
                        result=await runtime.run(task,{},resources,properties,project=project,environment='qa',
                            entry_activity_id=task.activities[0].id,event_output=event('west'))
                    self.assertEqual(result.status,'completed',[l['message'] for l in result.logs if l['level']=='ERROR'][:5])
                    self.assertEqual(len(started),2)
                    data=result.task_outputs['ai-main-task-enrichment']['output']['data']
                    self.assertEqual(data['CheckInventory']['rows'],[{'sku':'A','qty':7,'ranking':1}])
                    self.assertEqual(data['FetchCustomer'],{'ok':True})
                    self.assertEqual([x[0] for x in calls],['/login','/customers/18','/login','/customers/18','/customers/18','/quote/7/18','/reserve/7','/orders'])
                    self.assertEqual(seen,[None,'session-1',None,'session-2','session-2',None,None,None])
                    debugger=DebugManager(runtime)
                    session=debugger.start(project,task.id,{},resources,properties,[],environment='qa',pause_on_error=False)['sessionId']
                    try:
                        view=await debugger.trigger_event(session,event('east'))
                        self.assertEqual(view['status'],'listening',str(view.get('logs'))[-700:])
                        self.assertEqual([x[0] for x in calls[-4:]],['/customers/18','/quote/1/18','/notify','/orders'])
                    finally:
                        await debugger.stop(session)
                asyncio.run(run())
            finally:
                server.shutdown()
                server.server_close()

    def test_refuse_ambiguous_or_unsafe_plans(self):
        for statement in ('update inventory set qty = :qty','delete from inventory',
                          'delete from inventory where id > :limit','select * from t; delete from t',
                          'with d as (delete from t returning *) select * from d'):
            with self.subTest(statement=statement),self.assertRaises(ValueError):
                query_plan(statement)
        with self.assertRaisesRegex(ValueError,'independent'):
            generate(PROMPT.replace('PORT','9999').replace('Run FetchCustomer','Run ReserveStock'))
        with self.assertRaisesRegex(ValueError,'X-'):
            generate(PROMPT.replace('PORT','9999').replace('X-Session','Host'))
