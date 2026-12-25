"""Message stores, change detection, golden records, backup endpoints and the MCP endpoint."""
import asyncio
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app import http_failover, integration_stores as stores
from app.http_transport import HTTPFault, request
from app.integration_stores import StoreFault, control, execute
from app.models import Project
from app.runtime import WorkflowRuntime
from tests.test_execution_parity_matrix import act, chain, matrix, task

SCOPE = {'_storeScope': stores.scope_of('p', 'local')}


class StoreCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'stores.sqlite3'
        patcher = patch.dict(os.environ, {'MINA_INTEGRATION_STORES_FILE': str(self.file)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_op(self, operation, payload=None, **cfg):
        return execute(operation, {**SCOPE, **cfg}, payload)

    def control(self, action, **values):
        return control(SCOPE['_storeScope'], {'action': action, **values})

    def fault(self, kind, call, *args, **kwargs):
        with self.assertRaises(StoreFault) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.fault_type, kind)


class MessageStoreTests(StoreCase):
    def put(self, payload, **cfg):
        return self.run_op('store_message', payload, storeName='orders', **cfg)

    def take(self, **cfg):
        return self.run_op('take_message', storeName='orders', **cfg)

    def settle(self, taken, outcome, **cfg):
        return self.run_op('settle_message', storeName='orders', messageId=taken['messageId'], claimToken=taken['claimToken'], outcome=outcome, **cfg)

    def test_messages_are_delivered_in_order_with_exact_content(self):
        self.put({'amount': Decimal('12345678901234567.89'), 'name': 'Zoë'}, headers={'trace': '1'}, messageKey='a')
        self.put('second')
        first = self.take()
        self.assertEqual((first['payload'], first['headers'], first['messageKey'], first['attempt'], first['lastAttempt']),
                         ({'amount': Decimal('12345678901234567.89'), 'name': 'Zoë'}, {'trace': '1'}, 'a', 1, False))
        self.assertFalse(self.take()['found'], 'the next message waits while order is kept')
        self.assertEqual(self.take(keepOrder=False)['payload'], 'second')
        self.assertEqual(self.settle(first, 'delivered')['status'], 'delivered')
        self.fault('STORE_CLAIM_LOST', self.settle, first, 'delivered')

    def test_a_failed_delivery_retries_then_pauses_the_store_until_an_operator_resumes_it(self):
        self.put('x')
        first = self.take(maxAttempts=2)
        result = self.settle(first, 'failed', error='down', retrySeconds=60)
        self.assertEqual(result['status'], 'retry')
        self.assertTrue(result['nextAttemptAt'])
        self.assertFalse(self.take(maxAttempts=2)['found'])
        with sqlite3.connect(self.file) as db:
            db.execute('UPDATE stored_messages SET due=0')
        db.close()
        second = self.take(maxAttempts=2)
        self.assertTrue(second['lastAttempt'])
        self.assertEqual(self.settle(second, 'failed', error='still down')['status'], 'deactivated')
        self.assertEqual((self.take()['found'], self.take()['active']), (False, False))
        state = self.control('overview')['stores'][0]
        self.assertEqual((state['active'], state['waiting'], state['failed']), (False, 1, 1))
        self.assertIn('still down', state['reason'])
        self.assertTrue(self.control('activate', storeName='orders')['active'])
        self.assertEqual(self.take()['attempt'], 1)

    def test_the_last_attempt_can_drop_or_move_and_moved_messages_go_back(self):
        self.put('gone')
        self.assertEqual(self.settle(self.take(maxAttempts=1, failAction='drop'), 'failed')['status'], 'dropped')
        self.put({'id': 1}, messageKey='k')
        taken = self.take(maxAttempts=1, failAction='move', failStore='orders-failed')
        self.assertEqual(self.settle(taken, 'failed', error='bad')['status'], 'moved')
        page = self.control('browse', storeName='orders-failed')
        self.assertEqual((page['total'], page['items'][0]['origin'], page['items'][0]['error'], page['items'][0]['messageKey']), (1, 'orders', 'bad', 'k'))
        identity = page['items'][0]['id']
        self.assertEqual(self.control('redeliver', storeName='orders-failed', messageIds=[identity, 'missing'])['skipped'], 1)
        self.assertEqual(self.take(maxAttempts=1, failAction='drop')['messageId'], identity)

    def test_a_job_that_dies_during_the_last_attempt_does_not_block_the_store(self):
        self.put('one')
        self.put('two')
        self.take(maxAttempts=1, failAction='drop')
        with sqlite3.connect(self.file) as db:
            db.execute('UPDATE stored_messages SET due=1 WHERE token<>\'\'')
        db.close()
        self.assertEqual(self.take(maxAttempts=1, failAction='drop')['payload'], 'two')

    def test_limits_unique_keys_and_scopes(self):
        self.assertFalse(self.put('a', messageKey='k', uniqueKey=True)['duplicate'])
        self.assertTrue(self.put('b', messageKey='k', uniqueKey=True)['duplicate'])
        self.fault('STORE_FULL', self.put, 'c', maxMessages=1)
        self.fault('STORE_CONFIGURATION', self.take, failAction='move')
        self.fault('STORE_CONFIGURATION', self.take, maxAttempts=0)
        self.assertFalse(execute('take_message', {'storeName': 'orders', '_storeScope': 'other'}, None)['found'])

    def test_two_workers_never_take_the_same_message(self):
        for number in range(30):
            self.put(number)
        taken, lock = [], threading.Lock()

        def work():
            while (message := self.take(keepOrder=False))['found']:
                with lock:
                    taken.append(message['payload'])
        workers = [threading.Thread(target=work) for _ in range(4)]
        for worker in workers: worker.start()
        for worker in workers: worker.join()
        self.assertEqual(sorted(taken), list(range(30)))


class FindChangesTests(StoreCase):
    def find(self, records, **cfg):
        return self.run_op('find_changes', changeProfile='customers', records=records, **cfg)

    def confirm(self, found):
        return self.run_op('confirm_changes', changeProfile='customers', changeToken=found['changeToken'])

    def test_changes_repeat_until_they_are_confirmed(self):
        rows = [{'id': 1, 'name': 'A'}, {'id': '1', 'name': 'text key'}]
        first = self.find(rows)
        self.assertEqual((first['firstRun'], first['addedCount']), (True, 2))
        again = self.find(rows)
        self.assertEqual((again['firstRun'], again['addedCount']), (True, 2))
        self.fault('CHANGE_TOKEN_STALE', self.confirm, first)
        self.confirm(again)
        self.fault('CHANGE_TOKEN_STALE', self.confirm, again)
        nothing = self.find(rows)
        self.assertEqual((nothing['hasChanges'], nothing['unchangedCount'], nothing['firstRun']), (False, 2, False))
        changed = self.find([{'id': 1.0, 'name': 'B'}, {'id': 3}])
        self.assertEqual(changed['updated'], [{'before': rows[0], 'after': {'id': 1.0, 'name': 'B'}}])
        self.assertEqual((changed['added'], changed['deleted']), ([{'id': 3}], [rows[1]]))
        self.confirm(changed)
        self.assertFalse(self.find([{'id': 1, 'name': 'B'}, {'id': 3}])['hasChanges'])

    def test_compared_fields_partial_extracts_and_immediate_mode(self):
        self.find([{'id': 1, 'v': 1, 'seen': 1}, {'id': 2, 'v': 1}], confirmMode='immediate')
        self.assertFalse(self.find([{'id': 1, 'v': 1, 'seen': 9}, {'id': 2, 'v': 1}], compareFields='v')['hasChanges'])
        partial = self.find([{'id': 2, 'v': 2}], reportDeletes=False)
        self.assertEqual((partial['deletedCount'], partial['updatedCount']), (0, 1))
        self.confirm(partial)
        self.assertEqual(self.find([{'id': 2, 'v': 2}])['deletedCount'], 1)
        self.fault('CHANGE_CONFIGURATION', self.find, [{'id': 1}, {'id': 1}])


class GoldenRecordTests(StoreCase):
    def match(self, source, source_id, record, **cfg):
        return self.run_op('golden_match', goldenDomain='customer', matchRules='email\nlastName, birthDate', source=source, sourceId=source_id, record=record, **cfg)

    def test_records_from_two_systems_share_one_golden_record(self):
        created = self.match('CRM', 1, {'email': 'Ann@X.com', 'lastName': 'Lee', 'birthDate': '1990-01-02', 'phone': ''})
        self.assertEqual(created['status'], 'created')
        linked = self.match('ERP', 'E1', {'email': ' ann@x.com', 'phone': '123', 'lastName': ''})
        self.assertEqual((linked['status'], linked['goldenId'], linked['matchedRule']), ('linked', created['goldenId'], 'email'))
        self.assertEqual((linked['record']['phone'], linked['record']['lastName']), ('123', 'Lee'))
        self.assertEqual(self.match('ERP', 'E1', {'phone': '123'})['status'], 'unchanged')
        self.assertEqual(self.match('ERP', 'E1', {'phone': '456'}, updateMode='fill')['status'], 'unchanged')
        self.assertEqual(self.match('ERP', 'E1', {'phone': '456'})['record']['phone'], '456')
        by_rule = self.match('WEB', 'w', {'lastName': 'LEE', 'birthDate': '1990-01-02'})
        self.assertEqual((by_rule['status'], by_rule['matchedRule']), ('linked', 'lastName,birthDate'))
        found = self.run_op('golden_get', goldenDomain='customer', source='ERP', sourceId='E1')
        self.assertEqual([row['source'] for row in found['sources']], ['CRM', 'ERP', 'WEB'])
        self.assertFalse(self.run_op('golden_get', goldenDomain='customer', goldenId='none')['found'])

    def test_unclear_records_wait_for_a_person(self):
        one = self.match('CRM', '1', {'email': 'a@x', 'lastName': 'A', 'birthDate': '1'})
        duplicate = self.match('CRM', '2', {'email': 'a@x', 'city': 'Oslo'})
        self.assertEqual((duplicate['status'], duplicate['reason'], duplicate['candidates']), ('quarantined', 'POTENTIAL_DUPLICATE', [one['goldenId']]))
        self.match('CRM', '2', {'email': 'a@x', 'city': 'Bergen'})
        page = self.control('quarantine', goldenDomain='customer')
        self.assertEqual((page['total'], json.loads(page['items'][0]['preview'])['city']), (1, 'Bergen'))
        self.control('link', goldenDomain='customer', quarantineId=page['items'][0]['id'], goldenId=one['goldenId'])
        self.assertEqual(self.match('CRM', '2', {'email': 'a@x'})['goldenId'], one['goldenId'])
        waiting = self.match('ERP', '9', {'email': 'new@x'}, whenNew='approve')
        self.assertEqual(waiting['reason'], 'NEEDS_APPROVAL')
        second = self.control('approve', goldenDomain='customer', quarantineId=waiting['quarantineId'])['goldenId']
        self.assertEqual(self.match('ERP', '9', {'email': 'new@x'}, whenNew='approve')['goldenId'], second)
        self.fault('GOLDEN_NOT_FOUND', self.control, 'reject', goldenDomain='customer', quarantineId=waiting['quarantineId'])
        self.control('merge', goldenDomain='customer', goldenId=one['goldenId'], mergeGoldenId=second)
        self.assertEqual(self.match('ERP', '9', {'email': 'new@x'})['goldenId'], one['goldenId'])
        self.assertEqual(self.control('golden', goldenDomain='customer', q='9')['items'][0]['goldenId'], one['goldenId'])

    def test_changed_rules_apply_to_existing_records_and_ambiguous_matches_stop(self):
        self.match('CRM', '1', {'email': 'a@x', 'tax': 7})
        self.match('CRM', '2', {'email': 'b@x', 'tax': 7.0})
        result = self.run_op('golden_match', goldenDomain='customer', matchRules='tax', source='ERP', sourceId='1', record={'tax': Decimal('7.00')})
        self.assertEqual((result['reason'], len(result['candidates'])), ('AMBIGUOUS', 2))
        self.fault('GOLDEN_CONFIGURATION', self.run_op, 'golden_match', goldenDomain='c', matchRules='', source='a', sourceId='1', record={'a': 1})


class _Endpoint(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def _reply(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        self.server.hits.append(self.command)
        reply = getattr(self.server, 'reply', None)
        body = json.dumps(reply(self.path) if reply else {'name': self.server.label}).encode()
        self.send_response(self.server.status)
        if getattr(self.server, 'location', None):
            self.send_header('Location', self.server.location)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    do_GET = do_POST = _reply

    def log_message(self, *_args): pass


class _Server(ThreadingHTTPServer):
    def handle_error(self, _request, _address): pass  # a client that closes its connection is expected


class BackupEndpointTests(unittest.TestCase):
    def setUp(self):
        http_failover._STATE.clear(); http_failover._TURN.clear()

    def server(self, label, status=200):
        server = _Server(('127.0.0.1', 0), _Endpoint)
        server.label, server.status, server.hits = label, status, []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        return server, f'http://127.0.0.1:{server.server_address[1]}'

    def send(self, primary, *backups, **cfg):
        return request({'url': '/x', 'resourceId': 'r', **cfg}, {'baseUrl': primary, 'backupUrls': '\n'.join(backups), 'suspendSeconds': 1})

    def test_failover_suspends_the_endpoint_and_returns_to_it(self):
        first, primary = self.server('primary', 503)
        _second, backup = self.server('backup')
        self.assertEqual(self.send(primary, backup)['body'], {'name': 'backup'})
        self.send(primary, backup)
        self.assertEqual(len(first.hits), 1, 'the suspended endpoint is not tried again')
        self.assertEqual(http_failover.snapshot()[0]['endpoint'], primary)
        first.status = 200
        time.sleep(1.1)
        result = self.send(primary, backup)
        self.assertEqual((result['body'], result['endpoint'], http_failover.snapshot()), ({'name': 'primary'}, primary, []))

    def test_writes_move_only_when_the_endpoint_did_not_process_them(self):
        first, failing = self.server('primary', 503)
        second, backup = self.server('backup')
        with self.assertRaises(HTTPFault):
            self.send(failing, backup, method='POST', body={'a': 1})
        self.assertEqual(second.hits, [])
        http_failover._STATE.clear()
        self.assertEqual(self.send(failing, backup, method='POST', body={}, headers={'Idempotency-Key': '1'})['body'], {'name': 'backup'})
        http_failover._STATE.clear()
        self.assertEqual(self.send('http://127.0.0.1:9', backup, method='POST', body={})['body'], {'name': 'backup'})
        self.assertEqual(len(first.hits), 2)

    def test_a_structured_or_contract_post_is_not_sent_twice(self):
        contract = json.dumps({'openapi': '3.0.0', 'info': {'title': 't', 'version': '1'}, 'paths': {'/x': {
            'post': {'operationId': 'add', 'responses': {'200': {'description': 'ok'}}}, 'get': {'operationId': 'read', 'responses': {'200': {'description': 'ok'}}}}}})
        contract = {'openApiDocument': contract, 'validateResponse': False}
        first, failing = self.server('primary', 503)
        second, backup = self.server('backup')
        for cfg in ({'RestInputRequest': {'Config': {'Method': 'POST'}}}, {**contract, 'operationId': 'add'},
                    {'method': 'POST', 'headers': {'Idempotency-Key': ''}}):
            http_failover._STATE.clear()
            with self.assertRaises(HTTPFault):
                self.send(failing, backup, **cfg)
        self.assertEqual((first.hits, second.hits), (['POST'] * 3, []))
        for cfg in ({**contract, 'operationId': 'read'}, {'RestInputRequest': {'Headers': {'Idempotency-Key': '1'}, 'Config': {'Method': 'POST'}}}):
            http_failover._STATE.clear()
            self.assertEqual(self.send(failing, backup, **cfg)['body'], {'name': 'backup'})

    def test_an_invalid_header_does_not_suspend_the_endpoints(self):
        _first, primary = self.server('primary')
        _second, backup = self.server('backup')
        with self.assertRaises(HTTPFault) as caught:
            self.send(primary, backup, headers={'X-Name': ' '})
        self.assertEqual((caught.exception.fault_type, http_failover.snapshot()), ('HTTP_CONFIGURATION', []))

    def test_a_request_with_its_own_address_is_sent_once(self):
        _first, primary = self.server('primary')
        _second, backup = self.server('backup')
        own, address = self.server('own', 503)
        port = int(address.rsplit(':', 1)[1])
        for config in ({'RequestURI': address + '/x'}, {'port': port}):
            with self.assertRaises(HTTPFault):
                self.send(primary, backup, RestInputRequest={'Config': config})
        self.assertEqual((len(own.hits), http_failover.snapshot()), (2, []))

    def test_a_write_is_not_repeated_when_only_the_redirect_target_is_down(self):
        first, primary = self.server('primary', 307)
        first.location = 'http://127.0.0.1:9/x'
        second, backup = self.server('backup')
        # Only a request without a body or special headers may leave its origin.
        with self.assertRaises(HTTPFault):
            self.send(primary, backup, method='POST', followRedirects=True, retryCount=2)
        self.assertEqual((first.hits, second.hits), (['POST'], []))
        http_failover._STATE.clear()
        self.assertEqual(self.send(primary, backup, followRedirects=True)['body'], {'name': 'backup'})

    def test_the_remaining_time_does_not_create_clients_and_a_busy_pool_is_not_a_failed_endpoint(self):
        from app import http_transport
        seen = []
        _server, primary = self.server('primary')
        with unittest.mock.patch.object(http_transport, '_request', side_effect=lambda cfg: seen.append(cfg) or {'statusCode': 200}):
            for _ in range(3):
                self.send(primary, 'http://127.0.0.1:9', httpVersion='3', activityTimeoutSeconds=20)
        self.assertEqual(len({http_transport._fingerprint(cfg) for cfg in seen}), 1)
        self.assertTrue(all(0 < cfg['_remainingSeconds'] <= 20 and cfg['activityTimeoutSeconds'] == 20 for cfg in seen))
        busy = http_transport._local_limit(HTTPFault('HTTP pool timeout', 'HTTP_TIMEOUT', 504))
        answers = iter([busy, {'statusCode': 200}])

        def answer(_cfg):
            value = next(answers)
            if isinstance(value, Exception):
                raise value
            return value
        with unittest.mock.patch.object(http_transport, '_request', side_effect=answer):
            self.assertEqual(self.send(primary, 'http://127.0.0.1:9', method='POST')['endpoint'], 'http://127.0.0.1:9')
        self.assertEqual(http_failover.snapshot(), [])

    def test_odata_pages_stay_on_the_endpoint_that_answered(self):
        from app import odata_connector
        first, failing = self.server('primary', 503)
        for link in ('{base}/v/Orders?page=2', 'Orders?page=2'):
            second, backup = self.server('backup')
            second.reply = lambda path: {'value': [{'id': 2}]} if 'page=2' in path else {'value': [{'id': 1}], '@odata.nextLink': link.format(base=backup)}
            http_failover._STATE.clear()
            connection = {'baseUrl': failing + '/v', 'backupUrls': backup + '/v', 'resourceId': 'o'}
            result = odata_connector.query({'url': 'Orders'}, 'http', connection)
            self.assertEqual(([row['id'] for row in result['records']], len(second.hits)), ([1, 2], 2))
        self.assertEqual(len(first.hits), 2)

    def test_http3_reports_a_connection_lost_after_sending_as_possibly_processed(self):
        import httpx
        import ssl
        from app.http3_client import HTTP3Transport

        class Lost(HTTP3Transport):
            async def exchange(self, request, content):
                raise self.error
        client = Lost(ssl.create_default_context(), 1000, 1000, 5)
        for error, expected in ((httpx.RemoteProtocolError('closed'), httpx.RemoteProtocolError), (ConnectionError('refused'), httpx.ConnectError)):
            client.error = error
            with self.assertRaises(expected):
                client.handle_request(httpx.Request('POST', 'https://h/x', content=b'1'))

    def test_round_robin_and_status_without_faults(self):
        _a, one = self.server('one')
        b, two = self.server('two')
        names = [self.send(one, two, loadBalancing='round_robin')['body']['name'] for _ in range(4)]
        self.assertEqual(names, ['one', 'two', 'one', 'two'])
        b.status = 502
        names = {self.send(one, two, loadBalancing='round_robin', raiseForStatus=False)['body']['name'] for _ in range(4)}
        self.assertEqual(names, {'one'})
        with self.assertRaises(HTTPFault) as caught:
            self.send(one, 'ftp://x')
        self.assertEqual(caught.exception.fault_type, 'HTTP_CONFIGURATION')

    def test_suspension_grows_up_to_the_maximum(self):
        for now, seconds in ((0, 30), (31, 60), (100, 100), (300, 100)):
            http_failover.suspend('g', 'u', 30, 2, 100, 'x', now=now)
            self.assertEqual(http_failover._STATE['g', 'u']['seconds'], seconds)


def mcp_project():
    schema = {'type': 'object', 'properties': {'id': {'type': 'integer'}}, 'required': ['id']}
    lookup = task('lookup', [act('start', 'start', interfaceSchemaText=json.dumps(schema)),
                             act('fail', 'throw', message='secret detail', faultType='X'), act('end', 'end', inputMappings={'order': '${input.id}', 'note': '${input.note}'})],
                  [])
    lookup.kind = 'subtask'
    lookup.name = 'Find Order'
    from tests.test_execution_parity_matrix import edge
    lookup.transitions = [edge('start', 'fail', 'success_condition', '${input.id} == 13'), edge('start', 'end', 'success_no_match')]
    main = task('main', [act('start', 'start'), act('mcp', 'basic', operation='mcp_server', mcpTools='lookup | find_order | Finds an order', allowedOrigins='https://ok.example'),
                         act('end', 'end', inputMappings={'reply': '${activities.mcp.output}'})], chain('start', 'mcp', 'end'))
    return Project(id='mcp', name='Order Tools', tasks=[main, lookup], active_environment='local')


class McpServerTests(unittest.TestCase):
    def ask(self, body, headers=None, method='POST'):
        project = mcp_project()
        result = asyncio.run(WorkflowRuntime().run(project.tasks[0], {'method': method, 'headers': headers or {}, 'body': body}, {}, {},
                                                   project=project, environment='local'))
        self.assertEqual(result.status, 'completed', result.logs)
        return result.output['reply']

    def rpc(self, name, params=None, **kwargs):
        return self.ask({'jsonrpc': '2.0', 'id': 1, 'method': name, **({'params': params} if params is not None else {})}, **kwargs)

    def test_an_agent_can_connect_list_and_call_tools(self):
        first = self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {}})['body']['result']
        self.assertEqual((first['protocolVersion'], first['serverInfo']['name'], first['capabilities']), ('2025-06-18', 'Order Tools', {'tools': {}}))
        self.assertEqual(self.ask({'jsonrpc': '2.0', 'method': 'notifications/initialized'})['statusCode'], 202)
        tool = self.rpc('tools/list')['body']['result']['tools'][0]
        self.assertEqual((tool['name'], tool['description'], tool['inputSchema']['required']), ('find_order', 'Finds an order', ['id']))
        reply = self.rpc('tools/call', {'name': 'find_order', 'arguments': {'id': 7, 'note': '${properties.secret}'}})
        self.assertEqual(reply['body']['result']['structuredContent'], {'order': 7, 'note': '${properties.secret}'})
        self.assertEqual((reply['toolName'], reply['isError']), ('find_order', False))

    def test_errors_are_told_to_the_caller_without_internals(self):
        invalid = self.rpc('tools/call', {'name': 'find_order', 'arguments': {'id': 'x'}})['body']['result']
        self.assertTrue(invalid['isError'])
        failed = self.rpc('tools/call', {'name': 'find_order', 'arguments': {'id': 13}})['body']['result']
        self.assertTrue(failed['isError'])
        self.assertNotIn('secret detail', json.dumps(failed))
        self.assertEqual(self.rpc('tools/call', {'name': 'main'})['body']['error']['code'], -32602)
        self.assertEqual(self.rpc('resources/list')['body']['error']['code'], -32601)
        self.assertEqual(self.ask('{')['body']['error']['code'], -32700)
        self.assertEqual(self.ask([])['statusCode'], 400)
        self.assertEqual(self.rpc('ping', headers={'Origin': 'https://evil.example'})['statusCode'], 403)
        self.assertEqual(self.rpc('ping', headers={'origin': 'https://ok.example'})['statusCode'], 200)
        self.assertEqual(self.rpc('ping', headers={'MCP-Protocol-Version': '1999-01-01'})['statusCode'], 400)
        self.assertEqual(self.ask({}, method='GET')['statusCode'], 405)

    def test_the_message_itself_and_batches_are_answered(self):
        from app import mcp_server
        project = mcp_project()

        async def call(_task, arguments):
            return arguments

        def execute(request):
            return asyncio.run(mcp_server.execute({'mcpTools': 'lookup | find_order', 'request': request}, None, project, 'main', call))
        ping = {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}
        self.assertEqual(execute(ping)['body'], {'jsonrpc': '2.0', 'id': 1, 'result': {}})
        batch = [ping, {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                 {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'find_order', 'arguments': {'id': 4}}}]
        old, new = {'MCP-Protocol-Version': '2025-03-26'}, {'MCP-Protocol-Version': '2025-06-18'}
        answer = execute({'headers': old, 'body': batch})
        self.assertEqual(([item['id'] for item in answer['body']], answer['statusCode'], answer['toolName']), ([1, 2], 200, 'find_order'))
        self.assertEqual(execute({'headers': old, 'body': batch[1:2]})['statusCode'], 202)
        self.assertEqual(execute({'headers': old, 'body': [ping] * 51})['statusCode'], 400)
        self.assertEqual(execute({'headers': new, 'body': batch})['statusCode'], 400)

    def test_an_interface_that_refers_to_a_definition_is_offered_whole(self):
        from app import mcp_server
        project = mcp_project()
        schema = {'$ref': '#/$defs/order', '$defs': {'order': {'type': 'object', 'required': ['id'], 'properties': {'id': {'type': 'integer'}}}}}
        project.tasks[1].activities[0].config['interfaceSchemaText'] = json.dumps(schema)
        self.assertEqual(mcp_server._contract(project, project.tasks[1]), {**schema, 'type': 'object'})


def store_project():
    flow = task('main', [
        act('start', 'start'),
        act('put', 'basic', operation='store_message', storeName='out', inputMappings={'payload': '${input.order}', 'messageKey': '${input.order.id}'}),
        act('take', 'basic', operation='take_message', storeName='out', maxAttempts=2, failAction='move', failStore='failed'),
        act('settle', 'basic', operation='settle_message', storeName='out', outcome='delivered',
            inputMappings={'messageId': '${activities.take.output.messageId}', 'claimToken': '${activities.take.output.claimToken}'}),
        act('find', 'basic', operation='find_changes', changeProfile='orders', inputMappings={'records': '${input.rows}'}),
        act('confirm', 'basic', operation='confirm_changes', changeProfile='orders', inputMappings={'changeToken': '${activities.find.output.changeToken}'}),
        act('match', 'basic', operation='golden_match', goldenDomain='customer', matchRules='email',
            inputMappings={'source': '${input.source}', 'sourceId': '${input.sourceId}', 'record': '${input.customer}'}),
        act('get', 'basic', operation='golden_get', goldenDomain='customer', inputMappings={'goldenId': '${activities.match.output.goldenId}'}),
        act('end', 'end', inputMappings={'taken': '${activities.take.output.payload}', 'key': '${activities.take.output.messageKey}',
                                         'settled': '${activities.settle.output.status}', 'added': '${activities.find.output.addedCount}',
                                         'updated': '${activities.find.output.updatedCount}', 'kept': '${activities.confirm.output.recordsChanged}',
                                         'golden': '${activities.match.output.status}', 'record': '${activities.get.output.record}'}),
    ], chain('start', 'put', 'take', 'settle', 'find', 'confirm', 'match', 'get', 'end'))
    return Project(id='stores', name='Stores', tasks=[flow], active_environment='local')


class ExportParityTests(unittest.TestCase):
    def test_stores_changes_and_golden_records_keep_their_state_between_jobs(self):
        first = {'order': {'id': 7, 'amount': 12.5}, 'rows': [{'id': 1, 'v': 1}], 'source': 'CRM', 'sourceId': '1', 'customer': {'email': 'a@x', 'phone': ''}}
        second = {**first, 'rows': [{'id': 1, 'v': 2}, {'id': 2}], 'source': 'ERP', 'sourceId': 'E', 'customer': {'email': 'A@X', 'phone': '1'}}
        ran, _effects = matrix(self, 'stores', lambda _folder: store_project(), [('main', first), ('main', second)], debug_modes=('continue',))
        self.assertEqual([item['status'] for item in ran], ['completed', 'completed'], ran)
        self.assertEqual(ran[0]['output'], {'taken': first['order'], 'key': '7', 'settled': 'delivered', 'added': 1, 'updated': 0, 'kept': 1,
                                            'golden': 'created', 'record': first['customer']})
        self.assertEqual((ran[1]['output']['added'], ran[1]['output']['updated'], ran[1]['output']['golden'], ran[1]['output']['record']),
                         (1, 1, 'linked', {'email': 'A@X', 'phone': '1'}))

    def test_packages_and_libraries_include_the_tools(self):
        from app.integration_libraries import reachable_tasks
        from app.main import packaging_task_ids
        project = mcp_project()
        project.tasks[1].name = 'Find-Order'
        project.tasks[0].activities[1].config['mcpTools'] = 'default/find order | find'
        self.assertEqual(packaging_task_ids(project, ['main'], ['local'])[1], ['main', 'lookup'])
        self.assertEqual([item.id for item in reachable_tasks(project, 'local', 'main')], ['main', 'lookup'])

    def test_a_worker_reports_its_stores_and_loads_controls_only_on_the_main_thread(self):
        import asyncio
        import os
        import threading
        from unittest.mock import patch
        from app import integration_stores as stores
        from app.raw_python_support.runtime_ops import RuntimeOps
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {'MINA_INTEGRATION_STORES_FILE': str(Path(root, 's.sqlite3'))}):
            path, project = Path(root, 'status.json'), store_project()
            stores.execute('store_message', {'storeName': 'out', '_storeScope': stores.scope_of('stores', 'local')}, {'n': 1})
            ops = RuntimeOps(status_path=str(path))
            ops.watch(project)
            threads, read = set(), ops.controls
            ops.controls = lambda: (threads.add(threading.current_thread()), read())[1]

            async def once():
                loop = asyncio.create_task(ops.status_loop())
                while not path.exists():
                    await asyncio.sleep(0.02)
                loop.cancel()
            asyncio.run(asyncio.wait_for(once(), 20))
            document = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(threads, {threading.main_thread()})
        self.assertEqual([(row['name'], row['waiting']) for row in document['stores']['stores']], [('out', 1)])

    def test_an_operator_request_runs_in_the_exported_application(self):
        import subprocess
        import sys
        from app import raw_python
        from tests.test_execution_parity_matrix import clean_environment, export_path, isolated
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            with isolated(folder):
                export_path(store_project(), [], folder)
            application = next(folder.rglob('run.py'), None)
            self.assertIsNotNone(application)
            for request, code in (({'action': 'browse', 'storeName': 'out'}, 0), ({'action': 'activate', 'storeName': 'none'}, 4)):
                job = folder / 'job.json'
                job.write_text(json.dumps({'mode': 'store', 'input': request}), encoding='utf-8')
                done = subprocess.run([sys.executable, 'run.py', '--replay-file', str(job)], cwd=application.parent,
                                      capture_output=True, text=True, env=clean_environment(folder), timeout=120)
                self.assertEqual(done.returncode, code, done.stderr)
                report = json.loads(done.stdout.strip().splitlines()[-1])
                self.assertEqual((report.get('output') or {}).get('total', report.get('fault', {}).get('faultCode')), 0 if code == 0 else 'STORE_NOT_FOUND')

    def test_the_same_flows_run_in_studio_debug_and_the_exported_application(self):
        ran, _effects = matrix(self, 'mcp', lambda _folder: mcp_project(), [
            ('main', {'body': {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}}),
            ('main', {'body': {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'find_order', 'arguments': {'id': 5}}}})],
            debug_modes=('continue',))
        self.assertEqual(ran[1]['output']['reply']['body']['result']['structuredContent']['order'], 5)
        self.assertEqual(ran[0]['output']['reply']['body']['result']['tools'][0]['inputSchema']['required'], ['id'])


if __name__ == '__main__':
    unittest.main()
