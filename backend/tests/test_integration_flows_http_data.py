"""HTTP and data integration flows through the real listener and runtime.

The HTTP listener is the production ASGI application (``ListenerApp``) driven
in-process; the handler mirrors ``main._start_http_listener``. SMTP, REST and
GraphQL peers are local servers, and the database is SQLite.
"""
import asyncio
import base64
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from app.http_server import ListenerApp, listener_config
from app.models import Activity, GroupDefinition, Project, SharedResource, TaskDefinition, Transition
from app.runtime import WorkflowRuntime


HMAC_SECRET = 'integration-flow-secret-0123456789abcdef'


def errors(result):
    return [entry['message'] for entry in result.logs if entry.get('level') == 'ERROR']


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier, config=config)


def chain(*ids):
    return [Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])]


ORDER_SCHEMA = json.dumps({
    'type': 'object', 'required': ['id', 'customer', 'lines'],
    'properties': {'id': {'type': 'integer'}, 'customer': {'type': 'string', 'minLength': 1},
                   'lines': {'type': 'array', 'minItems': 1, 'items': {
                       'type': 'object', 'required': ['sku', 'qty'],
                       'properties': {'sku': {'type': 'string'}, 'qty': {'type': 'integer', 'minimum': 1}}}}}})


def order_api(database):
    db = SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(database)})
    task = TaskDefinition(id='orders', name='Orders API', activities=[
        act('listen', 'http_listener', path='/orders', methods='POST'),
        act('validate', 'basic', operation='validate_document', schemaText=ORDER_SCHEMA, validationMode='fail',
            inputMappings={'document': '${activities.listen.output.body}'}),
        act('map', 'mapper', mappings=[
            {'target': 'id', 'source': '${activities.listen.output.body.id}'},
            {'target': 'customer', 'source': 'upperCase(${activities.listen.output.body.customer})'},
            {'target': 'lineCount', 'source': 'count(${activities.listen.output.body.lines})'}]),
        act('header', 'jdbc', operation='insert', resourceId='db', sql='insert into orders(id, customer, lines) values (?, ?, ?)',
            inputMappings={'parameters': ['${activities.map.output.id}', '${activities.map.output.customer}',
                                          '${activities.map.output.lineCount}']}),
        act('audit', 'jdbc', operation='insert', resourceId='db', sql='insert into audit(order_id) values (?)',
            inputMappings={'parameters': ['${activities.map.output.id}']}),
        act('reply', 'http_response', statusCode=201, inputMappings={'body': {
            'id': '${activities.map.output.id}', 'customer': '${activities.map.output.customer}'}}),
        act('invalid', 'catch', catchAll=False, errorType='VALIDATION'),
        act('reject', 'http_response', statusCode=400, inputMappings={'body': {
            'error': '${context.error.type}', 'details': '${context.error.details.errors}'}})],
        transitions=chain('listen', 'validate', 'map', 'header', 'audit', 'reply') + chain('invalid', 'reject'),
        groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx', member_activity_ids=['header', 'audit'],
                                config={'resourceId': 'db'})])
    return Project(id='flows-http', name='Orders', resources=[db], tasks=[task])


async def call_listener(project, task, requests, properties=None, path='/orders', listener_settings=None):
    """Serve ``task`` with the production listener and send ``requests`` concurrently."""
    runtime = WorkflowRuntime()
    resources = {r.id: r for r in project.resources}
    listener = next(a for a in task.activities if a.type == 'http_listener')
    results = []

    async def handle(metadata, payload):
        # Same contract as main._start_http_listener.handle.
        result = await runtime.run(task, payload, resources, properties or {}, listener.id, project, environment='local')
        results.append(result)
        if result.status != 'completed':
            raise RuntimeError('HTTP integration failed')
        return result.output

    cfg = listener_config(listener_settings or {}, listener.config)
    app = ListenerApp([((task.id, listener.id), cfg)], handle, cfg, warm_workers=False)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
            responses = await asyncio.gather(*(client.post(path, **request) for request in requests))
    finally:
        app.executor.shutdown(wait=False, cancel_futures=True)
    return responses, results, runtime


def order_database(folder):
    path = Path(folder) / 'orders.sqlite'
    connection = sqlite3.connect(path)
    connection.execute('create table orders (id integer primary key, customer text, lines integer)')
    connection.execute('create table audit (order_id integer, check (order_id < 1000))')
    connection.commit()
    connection.close()
    return path


def table(path, name):
    connection = sqlite3.connect(path)
    try:
        return connection.execute(f'select * from {name} order by rowid').fetchall()
    finally:
        connection.close()


class OrderApiFlowTests(unittest.TestCase):
    def test_valid_order_is_stored_and_answered_201_and_invalid_gets_400_details(self):
        with tempfile.TemporaryDirectory() as folder:
            database = order_database(folder)
            project = order_api(database)
            good = {'id': 7, 'customer': 'zo\u00eb', 'lines': [{'sku': 'A', 'qty': 1}, {'sku': 'B', 'qty': 2}]}
            bad = {'id': 'x', 'customer': '', 'lines': []}
            responses, results, _ = asyncio.run(call_listener(project, project.tasks[0], [{'json': good}, {'json': bad}]))
            created, rejected = responses
            self.assertEqual(created.status_code, 201, created.text)
            self.assertEqual(created.json(), {'id': 7, 'customer': 'ZO\u00cb'})
            self.assertEqual(rejected.status_code, 400, rejected.text)
            self.assertEqual(rejected.json()['error'], 'VALIDATION')
            paths = {item['path'] for item in rejected.json()['details']}
            self.assertTrue({'$.id', '$.customer', '$.lines'} <= paths, paths)
            self.assertEqual(table(database, 'orders'), [(7, 'ZO\u00cb', 2)])
            self.assertEqual(table(database, 'audit'), [(7,)])

    def test_database_failure_rolls_back_every_write_and_answers_500(self):
        with tempfile.TemporaryDirectory() as folder:
            database = order_database(folder)
            project = order_api(database)
            # The audit insert violates its check constraint after the header insert ran.
            order = {'id': 5000, 'customer': 'c', 'lines': [{'sku': 'A', 'qty': 1}]}
            responses, results, _ = asyncio.run(call_listener(project, project.tasks[0], [{'json': order}]))
            self.assertEqual(responses[0].status_code, 500)
            self.assertEqual(results[0].status, 'failed')
            self.assertEqual(table(database, 'orders'), [])
            self.assertEqual(table(database, 'audit'), [])

    def test_concurrent_requests_each_commit_once(self):
        with tempfile.TemporaryDirectory() as folder:
            database = order_database(folder)
            project = order_api(database)
            requests = [{'json': {'id': index, 'customer': f'c{index}', 'lines': [{'sku': 'A', 'qty': 1}]}}
                        for index in range(1, 21)]
            responses, results, runtime = asyncio.run(call_listener(project, project.tasks[0], requests))
            self.assertEqual([r.status_code for r in responses], [201] * 20, [errors(r) for r in results if r.status != 'completed'])
            self.assertEqual(sorted(row[0] for row in table(database, 'orders')), list(range(1, 21)))
            self.assertEqual(len(table(database, 'audit')), 20)
            self.assertEqual(runtime._active_execution, {})


class ExactJsonOverHttpTests(unittest.TestCase):
    def test_listener_and_rest_client_keep_exact_decimals_end_to_end(self):
        service = SlowService(delay=0)
        try:
            task = TaskDefinition(id='quote', name='Quote', activities=[
                act('listen', 'http_listener', path='/quote', methods='POST'),
                act('price', 'http', method='GET', url=service.base + '/price/A'),
                act('reply', 'http_response', statusCode=200, inputMappings={'body': {
                    'requested': '${activities.listen.output.body.amount}',
                    'upstream': '${activities.price.output.body}'}})],
                transitions=chain('listen', 'price', 'reply'))
            project = Project(id='flows-exact', name='Exact', tasks=[task])
            raw = b'{"amount": 98765432109876543.21}'
            responses, results, _ = asyncio.run(call_listener(
                project, task, [{'content': raw, 'headers': {'Content-Type': 'application/json'}}], path='/quote'))
            self.assertEqual(responses[0].status_code, 200, [errors(r) for r in results])
            body = json.loads(responses[0].content, parse_float=Decimal)
            self.assertEqual(body['requested'], Decimal('98765432109876543.21'))
        finally:
            service.close()


class SecureIntakeFlowTests(unittest.TestCase):
    def test_jwt_verified_payload_is_masked_before_logging(self):
        task = TaskDefinition(id='secure', name='Secure', activities=[
            act('listen', 'http_listener', path='/secure', methods='POST'),
            act('verify', 'basic', operation='jwt_verify', allowedAlgorithms='HS256', jwtSecret='${properties.jwt.secret}',
                issuer='partner', inputMappings={'token': '${activities.listen.output.body.token}'}),
            act('mask', 'basic', operation='data_mask', detectors='card,email', maskPaths='$.claims.ssn', maskMode='redact',
                inputMappings={'payload': '${activities.verify.output}'}),
            act('log', 'log', message='accepted', inputMappings={'payload': '${activities.mask.output.payload}'}),
            act('reply', 'http_response', statusCode=202, inputMappings={'body': {'sub': '${activities.verify.output.claims.sub}'}}),
            act('denied', 'catch', catchAll=False, errorType='JWT_SIGNATURE'),
            act('reject', 'http_response', statusCode=401, inputMappings={'body': {'error': '${context.error.type}'}})],
            transitions=chain('listen', 'verify', 'mask', 'log', 'reply') + chain('denied', 'reject'))
        project = Project(id='flows-secure', name='Secure', tasks=[task])
        import jwt
        claims = {'sub': 'u-1', 'iss': 'partner', 'exp': int(time.time()) + 300, 'email': 'pat@example.org',
                  'card': '4111 1111 1111 1111', 'ssn': '123-45-6789'}
        token = jwt.encode(claims, HMAC_SECRET, algorithm='HS256')
        forged = jwt.encode(claims, 'another-secret-0123456789abcdef0123', algorithm='HS256')
        responses, results, _ = asyncio.run(call_listener(
            project, task, [{'json': {'token': token}}, {'json': {'token': forged}}],
            properties={'jwt.secret': HMAC_SECRET}, path='/secure'))
        self.assertEqual(responses[0].status_code, 202, [errors(r) for r in results])
        self.assertEqual(responses[0].json(), {'sub': 'u-1'})
        self.assertEqual((responses[1].status_code, responses[1].json()), (401, {'error': 'JWT_SIGNATURE'}))
        logged = json.dumps([entry for result in results for entry in result.logs], default=str)
        for secret in ('pat@example.org', '4111 1111 1111 1111', '123-45-6789', HMAC_SECRET):
            self.assertNotIn(secret, logged)


class SlowService:
    def __init__(self, delay=0.05):
        self.calls, self.delay, self.lock = 0, delay, threading.Lock()
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                with service.lock:
                    service.calls += 1
                time.sleep(service.delay)
                data = json.dumps({'sku': self.path.rsplit('/', 1)[-1], 'price': '12345678901234567.89'}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class CacheAndRateLimitFlowTests(unittest.TestCase):
    def test_fifty_concurrent_jobs_share_cache_and_rate_limit(self):
        from app import integration_patterns
        integration_patterns.MEMORY_CACHE.clear()
        integration_patterns.MEMORY_LIMITER.clear()
        service = SlowService()
        try:
            task = TaskDefinition(id='price', name='Price', activities=[
                act('start', 'start'),
                act('cached', 'basic', operation='cache_get', cacheNamespace='prices', inputMappings={'cacheKey': '${input.sku}'}),
                act('limit', 'basic', operation='rate_limit', rateLimitKey='pricing-api', ratePerSecond=200, burst=5,
                    maxWaitSeconds=10),
                act('fetch', 'http', method='GET', inputMappings={'url': 'concat("' + service.base + '/price/", ${input.sku})'}),
                act('store', 'basic', operation='cache_put', cacheNamespace='prices', ttlSeconds=60,
                    inputMappings={'cacheKey': '${input.sku}', 'value': '${activities.fetch.output}'}),
                act('done', 'log', message='priced'),
                act('end', 'end', inputMappings={
                    'cached': '${activities.cached.output.hit}',
                    'price': '${activities.cached.output.value.price}', 'fetched': '${activities.fetch.output.price}'})],
                transitions=chain('start', 'cached') + chain('limit', 'fetch', 'store', 'done', 'end') + [
                    Transition(id='hit', source='cached', target='done', type='success_condition',
                               condition='${activities.cached.output.hit} == true'),
                    Transition(id='miss', source='cached', target='limit', type='success_no_match')],
                groups=[GroupDefinition(id='lock', type='critical_section', name='Single flight',
                                        member_activity_ids=['cached', 'limit', 'fetch', 'store', 'done'],
                                        config={'lockName': '${input.sku}'})])
            project = Project(id='flows-cache', name='Cache', tasks=[task])
            runtime = WorkflowRuntime()

            async def jobs():
                return await asyncio.gather(*(runtime.run(task, {'sku': f'S{index % 5}'}, {}, project=project)
                                              for index in range(50)))

            started = time.perf_counter()
            results = asyncio.run(jobs())
            elapsed = time.perf_counter() - started
            self.assertEqual([r.status for r in results], ['completed'] * 50, [errors(r) for r in results if r.status != 'completed'][:2])
            # One upstream call per distinct key: the critical section makes the
            # cache single-flight and every other job is a cache hit.
            self.assertEqual(service.calls, 5)
            self.assertEqual(sum(r.output['cached'] is True for r in results), 45)
            self.assertTrue(all((r.output['price'] if r.output['cached'] else r.output['fetched']) == '12345678901234567.89'
                                for r in results), [r.output for r in results][:3])
            self.assertLess(elapsed, 20)
            self.assertEqual(dict(runtime.group_locks), {})
        finally:
            service.close()


def csv_to_mail_task(inbox, archive, smtp_port):
    starter = act('poll', 'file', operation='poll', path=str(Path(inbox) / '*.csv'), includeExisting=True, pollInterval=1)
    task = TaskDefinition(id='csv', name='CSV report', activities=[
        starter,
        act('read', 'file', operation='read', inputMappings={'path': '${activities.poll.output.files.0.fullName}'}),
        act('parse', 'flat', operation='parse', fields='sku,qty,price', fieldTypes='string,integer,decimal', header=True,
            inputMappings={'text': '${activities.read.output.textContent}'}),
        act('sheet', 'excel', operation='write', sheetName='Orders', inputMappings={'records': '${activities.parse.output.records}'}),
        act('mail', 'basic', operation='email_send', resourceId='smtp', to='ops@example.test', subject='Orders report',
            textBody='Report attached', inputMappings={'from': 'concat("reports@example.test")', 'attachments': [
                {'name': 'orders.xlsx', 'contentBase64': '${activities.sheet.output.contentBase64}'}]}),
        act('archive', 'file', operation='rename', inputMappings={
            'path': '${activities.poll.output.files.0.fullName}',
            'destination': 'concat("' + str(archive).replace('\\', '/') + '/", ${activities.poll.output.files.0.fileName})'}),
        act('end', 'end', inputMappings={'rows': '${activities.parse.output.recordCount}'})],
        transitions=chain('poll', 'read', 'parse', 'sheet', 'mail', 'archive', 'end'))
    smtp = SharedResource(id='smtp', type='smtp', name='SMTP', config={'host': '127.0.0.1', 'port': smtp_port, 'security': 'none'})
    return Project(id='flows-file', name='Files', resources=[smtp], tasks=[task]), task, starter


async def poll_cycle(runtime, project, task, starter, seen):
    """One file-poller cycle, as main._continuous_event_loop runs it."""
    from app.file_operations import file_poll_events, file_poll_redeliver
    context = {'input': {}, 'vars': {}, 'last': {}, 'resources': {r.id: r for r in project.resources}, 'properties': {},
               'project': project, 'logs': [], 'activities': {}, 'context': {'taskId': task.id}}
    output = await runtime.execute_with_policy(starter, context)
    config = runtime.resolve(starter.config, context)
    output, seen = file_poll_events(output, config, seen)
    if not output['files']:
        return None, seen
    result = await runtime.run(task, output, context['resources'], {}, starter.id, project, event_output=output)
    if result.status != 'completed':
        seen = file_poll_redeliver(output, config, seen)
    return result, seen


class FileReportFlowTests(unittest.TestCase):
    def test_csv_drop_becomes_mailed_workbook_and_failed_files_are_polled_again(self):
        from openpyxl import load_workbook
        from tests.test_new_connectivity_activities import SmtpStub
        with tempfile.TemporaryDirectory() as folder:
            inbox, archive = Path(folder) / 'in', Path(folder) / 'archive'
            inbox.mkdir()
            archive.mkdir()
            (inbox / 'orders.csv').write_bytes('sku,qty,price\nCaf\u00e9,2,1.10\nB,3,12345678901234567.89\n'.encode())
            with SmtpStub('plain') as stub:
                port = stub.port
                project, task, starter = csv_to_mail_task(inbox, archive, closed_port())
                runtime = WorkflowRuntime()

                async def scenario():
                    # The mail server is down: the job fails before archiving.
                    failed, seen = await poll_cycle(runtime, project, task, starter, None)
                    project.resources[0].config['port'] = port
                    recovered, seen = await poll_cycle(runtime, project, task, starter, seen)
                    idle, seen = await poll_cycle(runtime, project, task, starter, seen)
                    return failed, recovered, idle

                failed, recovered, idle = asyncio.run(scenario())
                self.assertEqual(failed.status, 'failed')
                self.assertIsNotNone(recovered, 'the failed file was never polled again')
                self.assertEqual(recovered.status, 'completed', errors(recovered))
                self.assertEqual(recovered.output, {'rows': 2})
                self.assertIsNone(idle)
                self.assertEqual(len(stub.sessions[-1]['rcpt']), 1)
                message = message_from_bytes(stub.sessions[-1]['data'], policy=policy.default)
            attachment = next(message.iter_attachments())
            self.assertEqual(attachment.get_filename(), 'orders.xlsx')
            sheet = load_workbook(io.BytesIO(attachment.get_content()))['Orders']
            values = [[cell.value for cell in row] for row in sheet.iter_rows()]
            self.assertEqual(values[0], ['sku', 'qty', 'price'])
            self.assertEqual(values[1][:2], ['Caf\u00e9', 2])
            # Excel cannot hold 19 significant digits as a number; it must stay exact text.
            self.assertEqual(str(values[2][2]), '12345678901234567.89')
            self.assertEqual(sorted(p.name for p in archive.iterdir()), ['orders.csv'])
            self.assertEqual(list(inbox.iterdir()), [])


class GraphQLOrders:
    """Local GraphQL endpoint answering with the spec's graphql-response media type."""

    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert request['variables'] == {'status': 'OPEN'}, request
                data = ('{"data":{"orders":[{"id":"1","owner":"user1","total":12345678901234567.89},'
                        '{"id":"2","owner":"user2","total":0.1},{"id":"3","owner":"nobody","total":5}]}}').encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/graphql-response+json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/graphql'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class GraphQLLdapJdbcFlowTests(unittest.TestCase):
    def test_graphql_orders_enriched_from_ldap_in_a_loop_and_stored_exactly(self):
        import ldap3
        from unittest.mock import patch
        from app import directory_connectors
        server = ldap3.Server('directory.test', get_info=ldap3.NONE)
        seed = ldap3.Connection(server, user='cn=admin,dc=example,dc=com', password='pw', client_strategy=ldap3.MOCK_SYNC)
        seed.strategy.add_entry('cn=admin,dc=example,dc=com', {'objectClass': ['person'], 'sn': 'admin', 'userPassword': 'pw'})
        for index in (1, 2):
            seed.strategy.add_entry(f'uid=user{index},ou=People,dc=example,dc=com', {
                'objectClass': ['inetOrgPerson'], 'uid': f'user{index}', 'cn': f'\u00dcser {index}', 'sn': 'T',
                'mail': f'user{index}@example.test'})
        graphql = GraphQLOrders()
        try:
            with tempfile.TemporaryDirectory() as folder, \
                    patch.object(directory_connectors, '_STRATEGY', ldap3.MOCK_SYNC), \
                    patch.object(directory_connectors, '_server', lambda settings: server):
                database = Path(folder) / 'crm.sqlite'
                with sqlite3.connect(database) as connection:
                    connection.execute('create table owners (order_id text, mail text, name text, total text)')
                connection.close()
                task = TaskDefinition(id='enrich', name='Enrich', activities=[
                    act('start', 'start'),
                    act('orders', 'basic', operation='graphql_invoke', url=graphql.url,
                        query='query Orders($status: String) { orders(status: $status) { id owner total } }',
                        variables={'status': 'OPEN'}),
                    act('who', 'basic', operation='ldap_search', resourceId='ldap', baseDn='ou=People,dc=example,dc=com',
                        filter='(uid={account})', attributes='mail,cn',
                        inputMappings={'filterParameters': {'account': '${vars.order.owner}'}}),
                    act('store', 'jdbc', operation='insert', resourceId='db',
                        sql='insert into owners values (?, ?, ?, ?)', inputMappings={'parameters': [
                            '${vars.order.id}', '${activities.who.output.entries.0.attributes.mail.0}',
                            '${activities.who.output.entries.0.attributes.cn.0}', 'string(${vars.order.total})']}),
                    act('skip', 'log', message='owner not in directory'),
                    act('next', 'log', message='order done'),
                    act('end', 'end', inputMappings={'orders': 'count(${activities.orders.output.data.orders})'})],
                    transitions=chain('start', 'orders', 'who') + chain('store', 'next', 'end') + chain('skip', 'next') + [
                        Transition(id='found', source='who', target='store', type='success_condition',
                                   condition='${activities.who.output.count} > 0'),
                        Transition(id='missing', source='who', target='skip', type='success_no_match')],
                    groups=[GroupDefinition(id='each', type='for_each', name='Each order',
                                            member_activity_ids=['who', 'store', 'skip', 'next'],
                                            config={'collection': '${activities.orders.output.data.orders}',
                                                    'currentElementName': 'order'})])
                project = Project(id='flows-enrich', name='Enrich', tasks=[task], resources=[
                    SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(database)}),
                    SharedResource(id='ldap', type='ldap', name='LDAP', config={
                        'url': 'ldaps://directory.test', 'bindDn': 'cn=admin,dc=example,dc=com', 'bindPassword': 'pw',
                        'baseDn': 'dc=example,dc=com'})])
                result = asyncio.run(WorkflowRuntime().run(task, {}, {r.id: r for r in project.resources}, project=project))
                self.assertEqual(result.status, 'completed', errors(result))
                self.assertEqual(result.output, {'orders': 3})
                self.assertEqual(table(database, 'owners'), [
                    ('1', 'user1@example.test', '\u00dcser 1', '12345678901234567.89'),
                    ('2', 'user2@example.test', '\u00dcser 2', '0.1')])
        finally:
            graphql.close()


def closed_port():
    import socket
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class CancelMidTransactionTests(unittest.TestCase):
    def test_stop_during_a_transaction_rolls_back_and_releases_the_session(self):
        with tempfile.TemporaryDirectory() as folder:
            database = order_database(folder)
            db = SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(database)})
            task = TaskDefinition(id='slow', name='Slow', activities=[
                act('start', 'start'),
                act('write', 'jdbc', operation='insert', resourceId='db', sql="insert into orders values (1, 'x', 1)"),
                act('wait', 'basic', operation='sleep', duration=30, unit='seconds'),
                act('end', 'end')],
                transitions=chain('start', 'write', 'wait', 'end'),
                groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx', member_activity_ids=['write', 'wait'],
                                        config={'resourceId': 'db'})])
            project = Project(id='flows-cancel', name='Cancel', resources=[db], tasks=[task])
            runtime = WorkflowRuntime()

            async def scenario():
                job = asyncio.create_task(runtime.run(task, {}, {'db': db}, project=project))
                for _ in range(200):
                    await asyncio.sleep(.02)
                    if runtime._jdbc_transaction_workers and any(
                            entry.get('activityId') == 'wait' for entry in runtime._active_activity.values()):
                        break
                else:
                    self.fail('the job never reached the sleep inside the transaction')
                job.cancel()
                try:
                    await job
                except asyncio.CancelledError:
                    pass
                # The database lock is released: another writer commits at once.
                return await runtime.run(TaskDefinition(id='next', name='Next', activities=[
                    act('start', 'start'),
                    act('write', 'jdbc', operation='insert', resourceId='db', sql="insert into orders values (2, 'y', 1)",
                        ),
                    act('end', 'end')], transitions=chain('start', 'write', 'end')), {}, {'db': db}, project=project)

            started = time.perf_counter()
            after = asyncio.run(scenario())
            self.assertLess(time.perf_counter() - started, 10)
            self.assertEqual(after.status, 'completed', errors(after))
            self.assertEqual(table(database, 'orders'), [(2, 'y', 1)])
            self.assertEqual(runtime._jdbc_transaction_workers, {})
            self.assertFalse([t for t in threading.enumerate() if t.name.startswith('mina-jdbc-tx')])


class ResourceSoakTests(unittest.TestCase):
    def test_thousand_mixed_jobs_release_threads_connections_and_state(self):
        import gc
        with tempfile.TemporaryDirectory() as folder:
            database = order_database(folder)
            project = order_api(database)
            task = project.tasks[0]
            runtime = WorkflowRuntime()
            resources = {r.id: r for r in project.resources}
            listener = task.activities[0].id

            def payload(index):
                if index % 10 == 3:
                    return {'body': {'id': 'bad'}}  # validation fault -> 400 path
                if index % 10 == 7:
                    return {'body': {'id': 5000 + index, 'customer': 'c', 'lines': [{'sku': 'A', 'qty': 1}]}}  # rollback
                return {'body': {'id': index, 'customer': 'c', 'lines': [{'sku': 'A', 'qty': 1}]}}

            async def soak():
                statuses = []
                # Small concurrent batches: SQLite serialises writers, so wide
                # batches only measure its busy-wait, not resource handling.
                for start in range(0, 1000, 4):
                    batch = await asyncio.gather(*(runtime.run(task, payload(i), resources, {}, listener, project)
                                                   for i in range(start, start + 4)))
                    statuses.extend(r.status for r in batch)
                    if start == 0:
                        await asyncio.sleep(0)
                        baseline.append(threading.active_count())
                return statuses

            baseline = []
            statuses = asyncio.run(soak())
            gc.collect()
            self.assertEqual(statuses.count('failed'), 100)
            self.assertEqual(statuses.count('completed'), 900)
            self.assertEqual(len(table(database, 'orders')), 800)
            self.assertEqual(runtime._active_execution, {})
            self.assertEqual(runtime._jdbc_transaction_workers, {})
            self.assertEqual(len(runtime.acknowledgements), 0)
            self.assertFalse([t for t in threading.enumerate() if t.name.startswith('mina-jdbc-tx')])
            self.assertLessEqual(threading.active_count(), baseline[0] + 2)
            # Every transaction connection was closed: the database can be removed.
            still_open = []
            for connection in (o for o in gc.get_objects() if isinstance(o, sqlite3.Connection)):
                try:
                    files = [row[2] for row in connection.execute('pragma database_list')]
                except sqlite3.ProgrammingError:
                    continue  # closed
                if any(Path(name).name == database.name and Path(name).parent == database.parent for name in files if name):
                    still_open.append(connection)
            self.assertEqual(still_open, [])


if __name__ == '__main__':
    unittest.main()
