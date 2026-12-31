"""End-to-end local checks of generated variables, named steps and OAuth."""
import asyncio
import ipaddress
import json
import os
from pathlib import Path
import sqlite3
import ssl
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app.ai_build_service import build_design
from app.debugger import DebugManager
from app.models import Project, AIBuildRequest
from app.runtime import WorkflowRuntime


def generate(text):
    with patch.dict(os.environ, {'OPENAI_API_KEY':''}):
        return asyncio.run(build_design(AIBuildRequest(scope='project', requirement=text, router_framework=True)))


PROMPT = """Receive JSON from Kafka topic orders.in. Parse JSON.
Set a task variable named orderId from the parsed order.id.
Set a job shared variable named orderId.
Set application shared variable region to "West".
Get task variable orderId and log it.
Set HTTP header X-Order-ID from job variable orderId.
FetchCustomer: GET https://127.0.0.1:PORT/customers/{id}
CheckInventory: SELECT qty FROM inventory WHERE sku = :sku
ReserveStock: POST https://127.0.0.1:PORT/reserve
Obtain an OAuth2 client credentials token from https://127.0.0.1:PORT/token.
Cache the access token until expiry.
Use the bearer token to POST the order to https://127.0.0.1:PORT/orders."""


def serve(root, calls, responder=None):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, 'localhost')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
            .sign(key, hashes.SHA256()))
    (root/'cert.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (root/'key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get('content-length', '0')))
            auth = self.headers.get('Authorization')
            calls.append((self.path,auth,raw))
            code = 200
            if responder is not None:
                code, result = responder(self.path, self.headers, raw)
            elif self.path == '/token':
                code = 200 if auth == 'Basic ZGVtbzpxYQ==' and b'grant_type=client_credentials' in raw else 400
                token = str(sum(path=='/token' for path,_,_ in calls))
                result = {'access_token':'test-'+token,'expires_in':3600}
            else:
                if self.path == '/orders' and (not auth or b'reject-test' in raw):
                    code = 401
                if self.path == '/orders' and self.headers.get('X-Order-ID') != json.loads(raw)['order']['id']:
                    code = 422
                result = {'ok':True}
            body = json.dumps(result).encode()
            self.send_response(code)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_POST
    server = ThreadingHTTPServer(('127.0.0.1',0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(root/'cert.pem',root/'key.pem')
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def prepare(root, port):
    draft = generate(PROMPT.replace('PORT',str(port)))
    project = Project.model_validate({**draft['project'],'id':'auto-qa'})
    db = root/'qa.db'
    with sqlite3.connect(db) as conn:
        conn.execute('create table inventory(sku text, qty int)')
        conn.execute("insert into inventory values ('A',42)")
    conn.close()
    for r in project.resources:
        if r.type=='http':
            r.config['certificateAuthorityFile']=str(root/'cert.pem')
        if r.type=='kafka':
            r.config['mode']='memory'
        if r.type=='jdbc':
            r.config.update(driver='sqlite',url=str(db))
    values={'integration.auth.clientId':'demo','integration.auth.clientSecret':'qa'}
    props={v.key:values.get(v.key,v.value) for v in project.properties['qa']}
    return project, props, draft


class AutomationTests(unittest.TestCase):
    def test_conditional_subtasks_and_decision_fixtures(self):
        draft = generate('Receive JSON from Kafka topic orders.in. '
                         'ReserveStock: POST https://example.org/reserve. '
                         'Notify: POST https://example.org/notify. '
                         'If qty > 0 call ReserveStock otherwise call Notify. Send to Kafka topic out.')
        cases = draft['project']['test_suites']['AI Subtask decisions']['cases']
        self.assertEqual([c['name'] for c in cases], ['Route to ReserveStock','Route to Notify'])
        self.assertEqual(draft['verification']['passed'],draft['verification']['total'])

    def test_variable_scope_inference_and_partial_design(self):
        draft = generate('Receive JSON from Kafka topic orders.in. '
                         'Set variable region to "West" across jobs. '
                         'Set variable orderNumber from order.id across tasks. '
                         'Create separate subtasks named FetchCustomer, CheckInventory and ReserveStock. '
                         'Call them in order. Publish to Kafka topic orders.out.')
        variables = {v['name']:v['scope'] for v in draft['project']['shared_variables']}
        self.assertEqual(variables, {'region':'application','orderNumber':'job'})
        self.assertEqual(draft['verification']['status'],'partial')
        self.assertTrue(any('no implementation' in s for s in draft['verification']['issues']))

    def test_authentication_modes_and_secret_handling(self):
        for instruction, mode in [('Use basic authentication.', 'Basic'), ('Use a bearer token.', 'Bearer'),
                                  ('Use JWT.', 'Bearer'), ('Use an API key in header X-Client-Key.', None),
                                  ('Use mutual TLS.', None)]:
            with self.subTest(mode=instruction):
                draft = generate('Receive JSON from Kafka topic orders.in. '+instruction+' POST https://example.org/orders.')
                p = draft['project']
                cfg = next(r['config'] for r in p['resources'] if r['type']=='http')
                self.assertTrue(cfg['verifyTls'])
                self.assertEqual(cfg.get('authentication'), mode)
                if 'TLS' in instruction:
                    self.assertIn('clientCertificateFile', cfg)
                else:
                    self.assertTrue(any(row['data_type']=='password' and row['key'].startswith('integration.')
                                        for row in p['properties']['local']))
        with self.assertRaisesRegex(ValueError,'credentials'):
            generate('Receive JSON from Kafka topic orders.in. Client secret: private-test-value. POST https://example.org/orders.')
        with self.assertRaisesRegex(ValueError,'HTTPS endpoint'):
            generate('Receive JSON from Kafka topic orders.in. POST https://demo:password@example.org/orders.')

    def test_generated_flow(self):
        calls=[]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            server=serve(root,calls)
            try:
                p,props,draft=prepare(root,server.server_port)
                self.assertEqual(len(p.tasks),10)
                self.assertEqual(draft['verification']['status'],'partial')
                self.assertEqual(draft['verification']['passed'],draft['verification']['total'])
                self.assertEqual({v.scope for v in p.shared_variables},{'job','application'})
                self.assertEqual(p.tasks[1].task_variables[0].name,'orderId')
                resources={r.id:r for r in p.resources}
                router=p.tasks[0]
                async def exercise():
                    runtime=WorkflowRuntime()
                    debug=DebugManager(runtime)
                    for i,identifier in enumerate(['A','B','reject-test','C']):
                        order={'id':i,'sku':'A','order':{'id':identifier}}
                        event={'messages':[{'data':json.dumps(order)}],
                               'ackId':runtime.register_acknowledgement('kafka','fixture')}
                        if i==3:
                            session=debug.start(p,router.id,{},resources,props,[],environment='qa',pause_on_error=False)['sessionId']
                            try:
                                view=await debug.trigger_event(session,event)
                                self.assertEqual(view['status'],'listening',str(view['logs'])[-650:])
                            finally:
                                await debug.stop(session)
                        else:
                            run=await runtime.run(router, {}, resources,props,project=p,environment='qa',
                                                  entry_activity_id=router.activities[0].id,event_output=event)
                            self.assertEqual(run.status,'failed' if i==2 else 'completed',
                                             [l['message'] for l in run.logs if l.get('level')=='ERROR'][:3])
                            if i < 2:
                                data = run.task_outputs['ai-main-task-enrichment']['output']['data']
                                self.assertEqual(data['CheckInventory']['rows'], [{'qty':42}])
                                self.assertEqual(data['FetchCustomer'], {'ok':True})
                                self.assertEqual(run.activity_outputs['Get-job-orderId-0']['output']['value'],identifier)
                        self.assertEqual(json.loads(calls[-1][2]), order)
                asyncio.run(exercise())
                self.assertEqual([path for path,_,_ in calls if path.startswith('/customers/')],['/customers/'+str(n) for n in range(4)])
                self.assertTrue(all(not auth for path,auth,_ in calls if path.startswith('/customers/') or path=='/reserve'))
                # The server refuses the third order with 401: it is sent once more with a new token, then the job fails.
                self.assertEqual([auth for path,auth,_ in calls if path=='/orders'],['Bearer test-1']*3+['Bearer test-2','Bearer test-3'])
            finally:
                server.shutdown()
                server.server_close()
