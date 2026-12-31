"""No connector needs a restart of the application after the other system was gone.

Every test uses real sockets, processes and client libraries. MINA_RECONNECT_CYCLES
raises the number of interruptions of the endurance tests (default 20).
"""
import asyncio
import gc
import json
import logging
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch

import psutil

from app import http_policy, http_transport, integration_patterns, java_bridge, jdbc, jdbc_pool, main, mqtt_connector, retry_policy, sap
from app.hl7 import HL7Fault, mllp_send
from app.http_transport import HTTPFault
from app.models import Project
from app.raw_python import engine_python_files
from app.retry_policy import ListenerLink, sign_in_refused
from app.runtime import WorkflowRuntime
from tests import reconnect_fixtures as fixtures
from tests.test_mllp_listener import Sender, message
from tests.test_mqtt_connector import FakeBroker

CYCLES = int(os.environ.get('MINA_RECONNECT_CYCLES') or 20)
FAST = {'MINA_RECONNECT_INITIAL_SECONDS': '0.05', 'MINA_RECONNECT_MAX_SECONDS': '0.3', 'MINA_RECONNECT_SIGNIN_SECONDS': '0.1'}


def wait_until(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError('Timed out waiting')
        time.sleep(.02)


def resources_in_use():
    gc.collect()
    process = psutil.Process()
    return threading.active_count(), len(process.net_connections()), process.memory_info().rss


class Listener:
    """The Studio Run loop of one project in its own thread; records every job."""

    def __init__(self, kind, resource, config, workers=1, confirm=False):
        self.item = Project.model_validate({'id': f'{kind}-app', 'name': kind, 'resources': [
            {'id': 'link', 'name': 'Link', 'type': kind, 'config': resource}] if resource else [], 'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
                {'id': 'receive', 'name': 'Receive', 'type': kind, 'config': {'resourceId': 'link', **config}},
                *([{'id': 'confirm', 'name': 'Confirm', 'type': 'confirm', 'config': {'inputMappings': {'ackId': '${activities.receive.output.ackId}'}, 'failIfMissing': True}}] if confirm else []),
                {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}}],
                'transitions': [{'id': 't', 'source': 'receive', 'target': 'confirm'}, {'id': 'u', 'source': 'confirm', 'target': 'end'}] if confirm
                else [{'id': 't', 'source': 'receive', 'target': 'end'}]}]})
        self.jobs, self.logs, self.workers, self.pause = [], [], workers, 0

    def __enter__(self):
        ready = threading.Event()
        self.thread = threading.Thread(target=lambda: asyncio.run(self._run(ready)), daemon=True)
        self.thread.start()
        ready.wait(10)
        return self

    async def _run(self, ready):
        self.runtime, task = WorkflowRuntime(), self.item.tasks[0]
        run = self.runtime.run

        async def record(task, output, *args, **kwargs):
            if self.pause:
                await asyncio.sleep(self.pause * random.random())
            result = await run(task, output, *args, **kwargs)
            body = output.get('Data') or output.get('body') or (output.get('messages') or [{}])[0].get('data')
            self.jobs.append((body.decode() if isinstance(body, bytes) else body, result.status))
            return result

        def log(_project, _name, entries, *_args):
            self.logs += entries
        with (patch.object(self.runtime, 'run', record), patch.object(main, 'runtime', self.runtime), patch.object(main, '_publish_runtime_state'),
              patch.object(main, '_record_execution', new_callable=AsyncMock), patch.object(main, 'append_project_logs', log),
              patch.object(main, '_write_runtime_logs', new_callable=AsyncMock)):
            self.loop, link = asyncio.get_running_loop(), ListenerLink('Receive')
            self.tasks = [asyncio.create_task(main._continuous_event_loop(self.item, task, task.activities[0], 'local', link=link)) for _ in range(self.workers)]
            ready.set()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await asyncio.to_thread(self.runtime.close_publishers)

    def __exit__(self, *_error):
        started = time.monotonic()
        self.loop.call_soon_threadsafe(lambda: [task.cancel() for task in self.tasks])
        self.thread.join(30)
        self.stop_seconds = time.monotonic() - started
        if self.thread.is_alive():
            raise AssertionError('The listener did not stop')

    def lines(self, text):
        return [entry['message'] for entry in self.logs if text in entry.get('message', '')]

    def completed(self):
        return [body for body, status in self.jobs if status == 'completed']


@unittest.skipUnless(sys.platform in ('win32', 'linux'), 'socket counts')
class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, FAST))
        self.addCleanup(http_transport.close_clients)

    def stable(self, before, *, threads=6, sockets=8, megabytes=60):
        """Threads, sockets and memory did not grow with the number of interruptions."""
        deadline = time.monotonic() + 10
        while True:
            now = resources_in_use()
            if now[0] <= before[0] + threads and now[1] <= before[1] + sockets:
                break
            if time.monotonic() > deadline:
                self.fail(f'threads {before[0]} -> {now[0]}, sockets {before[1]} -> {now[1]}')
            time.sleep(.2)
        self.assertLess(now[2] - before[2], megabytes * 2 ** 20)


class LinkTests(ReconnectTests):
    def link(self, **environment):
        clock = [0.0]
        with patch.dict(os.environ, {'MINA_RECONNECT_INITIAL_SECONDS': '1', 'MINA_RECONNECT_MAX_SECONDS': '30', 'MINA_RECONNECT_SIGNIN_SECONDS': '30', **environment}):
            return ListenerLink('Orders', lambda: clock[0]), clock

    def test_a_ten_day_outage_backs_off_is_logged_sparingly_and_ends_with_its_duration(self):
        link, clock = self.link()
        lines, attempts = [], 0
        while clock[0] < 10 * 86400:
            failure = link.failed(1, ConnectionError('refused'))
            self.assertLessEqual(failure.delay, 30)
            self.assertGreaterEqual(failure.delay, .75)
            clock[0] += failure.delay
            attempts += 1
            if failure.message:
                lines.append(failure)
        self.assertGreater(attempts, 25000)
        self.assertEqual([line.level for line in lines[:2]], ['ERROR', 'WARNING'])
        self.assertLessEqual(len(lines), 10 * 288 + 1)
        self.assertTrue(link.down)
        self.assertRegex(link.working(1), r'Orders listener is connected again after 10 d.* \(\d+ failed attempts\)')
        self.assertFalse(link.down)
        self.assertIsNone(link.working(1))

    def test_a_link_that_fails_again_and_again_keeps_the_long_wait_and_does_not_flood_the_log(self):
        link, clock = self.link()
        delays, lines = [], 0
        for _ in range(500):
            failure = link.failed(1, ConnectionError('reset'))
            delays.append(failure.delay)
            lines += bool(failure.message)
            clock[0] += failure.delay
            lines += bool(link.working(1))
            clock[0] += .5
        self.assertGreaterEqual(min(delays[10:]), 22)
        self.assertLess(lines, 220)
        clock[0] += 3600
        self.assertLessEqual(link.failed(1, ConnectionError('reset')).delay, 1)

    def test_refused_credentials_are_reported_and_tried_slowly(self):
        link, clock = self.link()
        first = link.failed(1, ConnectionError('refused'))
        failure = link.failed(1, RuntimeError('Authentication failed: invalid password'))
        self.assertIn('refused the credentials', failure.message)
        self.assertGreater(failure.delay, 22)
        tries = 0
        while clock[0] < 86400:
            clock[0] += link.failed(1, RuntimeError('Login failed for user x')).delay
            tries += 1
        self.assertLess(tries, 420)  # a day
        self.assertLess(first.delay, 2)
        self.assertFalse(sign_in_refused(PermissionError(13, 'Permission denied: access denied')))

    def test_many_workers_are_one_outage(self):
        link, _ = self.link()
        messages = [link.failed(worker, ConnectionError('gone')).message for worker in range(8)]
        self.assertEqual(sum(bool(item) for item in messages), 1)
        self.assertEqual([bool(link.working(worker)) for worker in range(8)], [False] * 7 + [True])


class RedisTests(ReconnectTests):
    def setUp(self):
        super().setUp()
        self.server = fixtures.redis_server()
        self.proxy = fixtures.Proxy(self.server.port)
        self.addCleanup(self.server.stop)
        self.addCleanup(self.proxy.close)
        self.client = integration_patterns._redis_client(f'redis://127.0.0.1:{self.proxy.port}/0', 1)
        self.addCleanup(integration_patterns._REDIS.clear)

    def test_an_interruption_between_two_commands_is_not_noticed(self):
        before = resources_in_use()
        for number in range(CYCLES * 10):
            self.client.set('n', number)
            random.choice([self.proxy.cut, lambda: None])()
            if number % 50 == 0:
                self.proxy.down()
                threading.Timer(.2, self.proxy.up).start()
            self.assertEqual(self.client.get('n'), b'%d' % number)
        self.stable(before)

    def test_a_command_that_redis_did_run_is_not_repeated(self):
        import redis
        self.client.get('x')
        self.server.lose_reply = b'INCR'
        with self.assertRaises(redis.exceptions.ConnectionError):
            self.client.execute_command('INCR', 'jobs')
        self.assertEqual(self.client.get('jobs'), b'1')
        self.server.lose_reply = b'SET'
        with self.assertRaises(redis.exceptions.ConnectionError):
            self.client.set('nonce', '1', nx=True)
        self.server.lose_reply = b'GET'
        self.assertEqual(self.client.get('nonce'), b'1')  # reading is repeated

    def test_an_idle_connection_that_a_firewall_forgot_is_replaced_before_use(self):
        self.client.set('a', '1')
        self.proxy.freeze()
        for connection in self.client.connection_pool._available_connections:
            connection._mina_used -= 60
        self.assertEqual(self.client.execute_command('INCR', 'jobs'), 1)
        self.assertEqual(self.server.data[b'jobs'], b'1')

    def test_changing_addresses_do_not_reach_a_limit(self):
        for number in range(100):
            integration_patterns._redis_client(f'redis://127.0.0.1:{self.proxy.port}/{number}', 1)
        self.assertEqual(len(integration_patterns._REDIS), 32)
        self.assertIsNotNone(http_policy.redis_client({'policyRedisUrl': f'redis://127.0.0.1:{self.proxy.port}/1'}))


class HttpTests(ReconnectTests):
    def setUp(self):
        super().setUp()
        test = self
        self.requests, self.tokens, self.valid, self.token_delay, self.drops = [], 0, None, 0, 0

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_args):
                pass

            def handle_one_request(self):
                try:
                    super().handle_one_request()
                except OSError:
                    self.close_connection = True

            def reply(self, status, body):
                self.send_response(status)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                test.requests.append(('GET', self.path))
                if self.path == '/drop' and test.drops:
                    test.drops -= 1
                    self.close_connection = True
                    return
                expected = f'Bearer {test.valid}'
                self.reply(401 if self.path == '/secure' and self.headers.get('authorization') != expected else 200, b'{"ok": true}')

            def do_POST(self):
                self.rfile.read(int(self.headers.get('content-length') or 0))
                if self.path == '/token':
                    time.sleep(test.token_delay)
                    test.tokens += 1
                    test.valid = f'token-{test.tokens}'
                    return self.reply(200, json.dumps({'access_token': test.valid, 'expires_in': 864000}).encode())
                test.requests.append(('POST', self.path))
                if self.path == '/drop' and test.drops:
                    test.drops -= 1
                    self.close_connection = True
                    return
                self.reply(200, b'{"ok": true}')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.proxy = fixtures.Proxy(self.server.server_port)
        self.addCleanup(self.proxy.close)

    def request(self, method='GET', path='/', **config):
        body = {'body': {'a': 1}} if method == 'POST' else {}
        return http_transport.request({'url': f'http://127.0.0.1:{self.proxy.port}{path}', 'method': method, **body, **config})

    def test_a_server_that_ended_the_kept_connection_is_not_noticed(self):
        before = resources_in_use()
        for number in range(CYCLES * 10):
            self.assertEqual(self.request('GET' if number % 2 else 'POST')['statusCode'], 200)
            self.proxy.cut()
        self.assertEqual(len(self.requests), CYCLES * 10)
        self.stable(before)

    def test_reading_on_a_kept_connection_is_repeated_once_and_a_write_never(self):
        def sent(method, drops, kept=True):
            """Requests that reached the server, and the status or fault."""
            http_transport.close_clients()
            if kept:
                self.request()
            self.requests.clear()
            self.drops = drops
            try:
                outcome = self.request(method, '/drop', retryCount=3, retryDelayMs=1)['statusCode']
            except HTTPFault as fault:
                self.assertIn('127.0.0.1', str(fault))
                outcome = fault.fault_type
            return self.requests.count((method, '/drop')), outcome
        self.assertEqual(sent('GET', 1), (2, 200))  # the server is back
        self.assertEqual(sent('GET', 99), (2, 'HTTP_CONNECTIVITY'))  # it stays broken
        self.assertEqual(sent('GET', 99, kept=False), (1, 'HTTP_CONNECTIVITY'))  # not a stale connection
        self.assertEqual(sent('POST', 99), (1, 'HTTP_CONNECTIVITY'))
        self.drops = 0
        self.assertEqual(self.request('POST', '/drop')['statusCode'], 200)  # the next job works

    def test_a_silent_connection_costs_one_request_and_is_replaced(self):
        self.request()
        self.proxy.freeze()
        with self.assertRaises(HTTPFault):
            self.request('POST', timeoutSeconds=1)
        self.assertEqual(self.request('POST')['statusCode'], 200)

    def oauth(self, **config):
        return {'authentication': 'oauth2', 'oauthTokenUrl': f'http://127.0.0.1:{self.proxy.port}/token', 'oauthClientId': 'c', 'oauthClientSecret': 's',
                'allowInsecureOAuth': True, 'defaultConfidentiality': False, **config}

    def test_a_token_that_was_revoked_is_renewed_once(self):
        with patch.object(http_transport, 'secure_url', lambda url, cfg: url):
            self.request(path='/secure', **self.oauth())
            self.valid = 'rotated'
            self.assertEqual(self.request(path='/secure', **self.oauth())['statusCode'], 200)
            self.assertEqual(self.tokens, 2)

    def test_a_slow_token_service_does_not_stop_other_systems(self):
        with patch.object(http_transport, 'secure_url', lambda url, cfg: url):
            self.request(path='/secure', **self.oauth())
            self.token_delay = 2
            slow = threading.Thread(target=lambda: self.request(**self.oauth(oauthClientId='other')))
            slow.start()
            time.sleep(.3)
            started = time.monotonic()
            self.request(**self.oauth())
            self.assertLess(time.monotonic() - started, 1)
            slow.join()

    def test_a_renewed_certificate_file_is_used_and_old_clients_do_not_pile_up(self):
        import certifi
        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder, 'ca.pem')
            shutil.copyfile(certifi.where(), bundle)
            config = {'certificateAuthorityFile': str(bundle), 'baseUrl': 'x'}
            first = http_transport.client_for(config)
            self.assertIs(http_transport.client_for(config), first)
            key = http_transport._oauth_key(config)
            os.utime(bundle, (1, 1))
            self.assertIsNot(http_transport.client_for(config), first)
            self.assertEqual(http_transport._oauth_key(config), key)
        for number in range(200):
            http_transport.client_for({'baseUrl': str(number)})._mina_used -= 700
        self.assertLessEqual(len(http_transport._POOL), 128)


class DatabaseTests(ReconnectTests):
    def postgres(self):
        server = fixtures.postgres_server()
        self.addCleanup(server.stop)
        proxy = fixtures.Proxy(server.port)
        self.addCleanup(proxy.close)
        return server, proxy

    def test_a_silent_postgresql_session_is_replaced_in_bounded_time(self):
        server, proxy = self.postgres()
        opener = lambda: jdbc._connect_postgresql({'host': '127.0.0.1', 'port': proxy.port, 'username': 'a', 'password': 'b', 'database': 'c',
                                                   'sslMode': 'disable', 'timeoutSeconds': 5})
        pool = jdbc_pool.Pool(0, 5)
        sessions = [pool.borrow(opener, 1)[0] for _ in range(4)]
        self.assertEqual(sessions[0].info.get_parameters()['tcp_user_timeout'], '60000')
        with patch.object(jdbc_pool, 'PING_AFTER_SECONDS', 0), patch.object(jdbc_pool, 'PING_SECONDS', .5):
            for session in sessions:
                pool.give_back(session, True)
            again, reused = pool.borrow(opener, 1)
            self.assertTrue(reused)
            self.assertIs(again, sessions[-1])
            pool.give_back(again, True)
            proxy.freeze()
            started = time.monotonic()
            fresh, reused = pool.borrow(opener, 1)
            self.assertFalse(reused)
            self.assertLess(time.monotonic() - started, 3)  # one time limit, not one for each old session
            self.assertEqual((len(pool.idle), pool.used), (0, 1))
            fresh.close()

    @unittest.skipUnless(os.environ.get('MINA_TEST_MYSQLD'), 'Set MINA_TEST_MYSQLD to run the disposable MySQL server')
    def test_mysql_restarts_silent_connections_and_transactions(self):
        from tests.test_mysql_live import MySQLLiveTests as live
        live.setUpClass()
        self.addCleanup(live.tearDownClass)
        proxy = fixtures.Proxy(live.config['port'])
        self.addCleanup(proxy.close)
        config = {**live.config, 'port': proxy.port, 'maximumPoolSize': 3, 'maxPoolSize': 3, 'sslMode': 'DISABLED', 'allowPublicKeyRetrieval': True}
        run = lambda **values: jdbc.execute(config, values)
        run(operation='dynamic', sql='CREATE TABLE reconnect(id INT PRIMARY KEY)')
        before = resources_in_use()
        for number in range(CYCLES * 10):
            run(operation='insert', sql=f'INSERT INTO reconnect VALUES ({number})')
            random.choice([proxy.cut, lambda: (proxy.down(), proxy.up()), lambda: None])()
        self.assertEqual(run(sql='SELECT COUNT(*) AS n FROM reconnect')['rows'], [{'n': CYCLES * 10}])
        self.stable(before)
        # wait_timeout: the server itself ends every idle session
        jdbc.execute(live.config, {'operation': 'dynamic', 'sql': 'SET GLOBAL wait_timeout=1'})
        run(sql='SELECT 1 AS n')
        time.sleep(1.5)
        self.assertEqual(run(sql='SELECT 1 AS n')['rows'], [{'n': 1}])
        jdbc.execute(live.config, {'operation': 'dynamic', 'sql': 'SET GLOBAL wait_timeout=28800'})
        run(sql='SELECT 1 AS n')
        proxy.freeze()
        with patch.object(jdbc_pool, 'PING_AFTER_SECONDS', 0), patch.object(jdbc_pool, 'PING_SECONDS', 1):
            started = time.monotonic()
            self.assertEqual(run(sql='SELECT 1 AS n')['rows'], [{'n': 1}])
            self.assertLess(time.monotonic() - started, 4)
        # A transaction whose connection is lost fails as a whole and is never continued on a new one.
        session = jdbc.connect(config)
        cursor = session.cursor()
        cursor.execute('START TRANSACTION')
        cursor.execute('INSERT INTO reconnect VALUES (-1)')
        proxy.cut()
        with self.assertRaises(Exception):
            cursor.execute('INSERT INTO reconnect VALUES (-2)')
        with self.assertRaises(Exception):
            session.commit()
        self.assertEqual(run(sql='SELECT COUNT(*) AS n FROM reconnect WHERE id<0')['rows'], [{'n': 0}])


class BrokerTests(ReconnectTests):
    def test_rabbitmq(self):
        server = fixtures.rabbit_server()
        self.addCleanup(server.stop)
        proxy = fixtures.Proxy(server.port)
        self.addCleanup(proxy.close)
        proxy.down()  # not there yet when the application starts
        before = resources_in_use()
        total = CYCLES * 5
        with Listener('amqp', {'brokerType': 'RabbitMQ', 'amqpVersion': 'AMQP-0-9-1', 'mode': 'external', 'hostPort': f'127.0.0.1:1,127.0.0.1:{proxy.port}',
                               'connectionTimeoutMsec': 2000}, {'operation': 'receive', 'queueName': 'q', 'acknowledgeMode': 'Client'}, confirm=True) as listener:
            wait_until(lambda: listener.lines('listener error; reconnecting'))
            proxy.up()
            for number in range(total):
                server.queue.append(b'm%d' % number)
                if number % 5 == 0:
                    time.sleep(random.random() * .1)
                    random.choice([proxy.cut, lambda: (proxy.down(), time.sleep(.05), proxy.up())])()
            wait_until(lambda: len(server.acknowledged) >= total, 60)
            wait_until(lambda: len(listener.completed()) >= total)
        self.assertEqual({body.decode() for body in server.acknowledged}, {f'm{number}' for number in range(total)})
        self.assertEqual(len(server.acknowledged), total)
        self.assertTrue(listener.lines('connected again'))
        self.stable(before, threads=10, sockets=12)

    def test_kafka(self):
        try:
            cluster = fixtures.KafkaCluster()
        except (RuntimeError, AttributeError) as error:
            self.skipTest(str(error))
        self.addCleanup(cluster.close)
        from confluent_kafka import Producer
        producer = Producer({'bootstrap.servers': cluster.servers, 'message.timeout.ms': 60000})
        cluster.down()
        with Listener('kafka', {'bootstrapServers': cluster.servers, 'mode': 'external'},
                      {'operation': 'receive', 'topic': 'orders', 'groupId': 'g', 'timeout': .2, 'assignmentTimeout': 1, 'sessionTimeoutMs': 6000,
                       'heartbeatIntervalMs': 500}) as listener:
            wait_until(lambda: listener.lines('No Kafka broker answers'), 40)
            cluster.up()
            wait_until(lambda: listener.lines('connected again'), 40)
            total = max(20, CYCLES)
            for number in range(total):
                producer.produce('orders', b'k%d' % number, partition=number % 2)
                producer.flush(20)
                if number % 10 == 5:
                    cluster.down()
                    time.sleep(random.random())
                    cluster.up()
                cluster.leader(number % 2, 1 + number // 2 % 2)
            wait_until(lambda: len(set(listener.completed())) >= total, 60)
        self.assertEqual(set(listener.completed()), {f'k{number}' for number in range(total)})

    def test_an_idempotent_producer_that_can_never_publish_again_is_replaced(self):
        try:
            cluster = fixtures.KafkaCluster()
        except (RuntimeError, AttributeError) as error:
            self.skipTest(str(error))
        self.addCleanup(cluster.close)
        from tests.connector_fixtures import EngineMessaging

        async def check():
            engine = EngineMessaging()
            engine.runtime._kafka_executor = None
            send = lambda body: engine.call('kafka', 'publish', {'bootstrapServers': cluster.servers, 'mode': 'external'},
                                            {'topic': 'orders', 'enableIdempotence': True, 'waitForDelivery': True, 'message': body, 'publishTimeout': 20}, body)
            await send('one')
            first = next(iter(engine.runtime._publishers.values()))
            cluster.fail_requests(0, 45)  # OUT_OF_ORDER_SEQUENCE_NUMBER: fatal for an idempotent producer
            with self.assertRaises(RuntimeError):
                await send('two')
            result = await send('three')
            self.assertTrue(result['deliveryConfirmed'])
            self.assertIsNot(next(iter(engine.runtime._publishers.values())), first)
            self.assertNotIn(first, engine.runtime._kafka_pollers)
            await engine.close()
        asyncio.run(check())

    def test_pubsub(self):
        try:
            state = fixtures.pubsub_server()
        except ImportError as error:
            self.skipTest(str(error))
        self.addCleanup(lambda: state.stop())
        proxy = fixtures.Proxy(state.port)
        self.addCleanup(proxy.close)
        proxy.down()
        with Listener('pubsub', {'mode': 'external', 'projectId': 'p', 'authenticationType': 'emulator', 'emulatorHost': f'127.0.0.1:{proxy.port}'},
                      {'operation': 'receive', 'subscription': 's', 'receiveTimeout': 1}) as listener:
            wait_until(lambda: listener.lines('listener error; reconnecting'), 60)
            proxy.up()
            wait_until(lambda: listener.lines('connected again'), 60)
            total = CYCLES * 2
            for number in range(total):
                with state.lock:
                    state.queue.append(b'p%d' % number)
                time.sleep(random.random() * .1)
                if number % 5 == 0:
                    proxy.cut()
            wait_until(lambda: len(state.acknowledged) >= total, 90)
        self.assertEqual(sorted(state.acknowledged), sorted({b'p%d' % number for number in range(total)}))

    def test_mqtt_notices_a_silent_broker_and_returns_what_it_acknowledged(self):
        broker = FakeBroker()
        self.addCleanup(broker.stop)
        proxy = fixtures.Proxy(broker.port)
        self.addCleanup(proxy.close)
        config = {'host': '127.0.0.1', 'port': proxy.port, 'topicFilter': 'a', 'qos': 1, 'keepAliveSeconds': 1, 'waitSeconds': 20, 'maxMessages': 5}
        threading.Timer(.4, proxy.freeze).start()
        started = time.monotonic()
        with self.assertRaises(mqtt_connector.MqttFault) as raised:
            mqtt_connector.execute('mqtt_receive', config, None)
        self.assertEqual(raised.exception.code, 'KEEP_ALIVE_TIMEOUT')
        self.assertLess(time.monotonic() - started, 5)
        broker.retained['a'] = (b'kept', 1)
        threading.Timer(.4, proxy.cut).start()
        self.assertEqual(mqtt_connector.execute('mqtt_receive', config, None)['count'], 1)

    def test_hl7_senders_come_back_after_every_interruption(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        proxy = fixtures.Proxy(port)
        self.addCleanup(proxy.close)
        before = resources_in_use()
        listener = Listener('basic', {}, {'operation': 'mllp_receive', 'host': '127.0.0.1', 'port': port, 'maxConnections': 4})
        with listener:
            Sender(port).close()
            for number in range(CYCLES * 5):
                sender = Sender(proxy.port)
                self.assertEqual(sender.send(message(f'A{number}'))['MSA-1'], 'AA')
                proxy.cut()
                sender.close()
            self.assertEqual(mllp_send({'host': '127.0.0.1', 'port': proxy.port, 'message': message('Z')}, None)['ackCode'], 'AA')
            proxy.down()
            with self.assertRaises(HL7Fault):
                mllp_send({'host': '127.0.0.1', 'port': proxy.port, 'message': message('Z'), 'connectTimeoutSeconds': 1}, None)
            proxy.up()
            self.assertEqual(mllp_send({'host': '127.0.0.1', 'port': proxy.port, 'message': message('Z')}, None)['ackCode'], 'AA')
        self.stable(before)

    def test_the_operating_system_watches_idle_connections(self):
        with socket.create_server(('127.0.0.1', 0)) as server, socket.create_connection(server.getsockname()) as client:
            retry_policy.keep_alive(client)
            self.assertTrue(client.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE))
            if hasattr(socket, 'TCP_KEEPIDLE'):
                self.assertEqual(client.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE), 60)


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK required')
class JavaTests(ReconnectTests):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(__file__).resolve().parents[2]
        cls.classes = Path(cls.folder.name, 'classes')
        sources = fixtures.write_java(Path(cls.folder.name, 'src'))
        subprocess.run(['javac', '-nowarn', '-encoding', 'UTF-8', '-d', str(cls.classes), str(root / 'java-bridge/src/com/mina/bridge/MinaJavaBridge.java'),
                        *map(str, sources)], check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.broker = Path(tempfile.mkdtemp(dir=self.folder.name))
        (self.broker / 'queue').mkdir()
        self.enterContext(patch.object(java_bridge, '_classpath', return_value=(str(self.classes), [])))
        self.enterContext(patch.object(java_bridge, '_java_executable', return_value=shutil.which('java')))
        self.enterContext(patch.dict(os.environ, {'FAKE_SAP': str(self.broker), 'MINA_JMS_PROBE_SECONDS': '1'}))
        self.addCleanup(java_bridge.close_jms_senders, force=True)
        self.config = {'connectionFactoryClass': 'fixture.FolderJms', 'serverUrl': self.broker.as_posix(), 'mode': 'external', 'driverDirectory': str(self.classes)}

    def flag(self, name, on=True):
        path = self.broker / name
        path.write_text('x') if on else path.unlink(missing_ok=True)

    def restart(self):
        (self.broker / 'epoch').write_text(str(random.random()))

    def children(self):
        found = []
        for child in psutil.Process().children(recursive=True):
            try:
                # Linux keeps an ended process as a zombie until the next send looks at it.
                if 'java' in child.name().lower() and child.status() != psutil.STATUS_ZOMBIE:
                    found.append(child)
            except (psutil.Error, OSError):
                pass  # it ended meanwhile
        return found

    def test_jms_listener(self):
        self.flag('down')
        total = CYCLES
        with Listener('jms', self.config, {'operation': 'receive_message', 'destination': 'q', 'receiveTimeout': 500}) as listener:
            wait_until(lambda: listener.lines('the broker is down'), 40)
            self.flag('down', False)
            wait_until(lambda: listener.lines('connected again'), 40)
            for number in range(total):
                path = self.broker / 'queue' / f'{number:05}'
                path.write_text(f'j{number}')
                path.rename(path.with_suffix('.msg'))
                if number % 2:
                    wait_until(lambda: not list((self.broker / 'queue').glob('*.msg')), 40)  # idle
                self.restart()
            wait_until(lambda: not list((self.broker / 'queue').glob('*.msg')), 60)
            wait_until(lambda: len(set(listener.completed())) >= total)
            self.flag('hang')
            self.restart()  # it hangs while it connects; Stop must still end at once
            time.sleep(1)
        self.assertLess(listener.stop_seconds, 10)
        self.assertEqual(set(listener.completed()), {f'j{number}' for number in range(total)})
        wait_until(lambda: not self.children())

    def test_jms_listener_notices_a_broker_that_vanished_silently(self):
        start = java_bridge.start_jms_listener

        def quick(config, destination, options):
            with patch.object(java_bridge, '_jms_subscription_values', wraps=lambda values: {'idleProbeTimeoutSeconds': 1}):
                return start(config, destination, options)
        with patch('app.runtime.start_jms_listener', quick):
            with Listener('jms', self.config, {'operation': 'receive_message', 'destination': 'q', 'receiveTimeout': 500}) as listener:
                (self.broker / 'queue' / '1.msg').write_text('first')
                wait_until(lambda: listener.completed(), 40)
                self.flag('silent')
                self.restart()
                (self.broker / 'queue' / '2.msg').write_text('second')
                wait_until(lambda: len(listener.completed()) == 2, 40)
        self.assertTrue(listener.lines('did not answer'))

    def test_a_killed_bridge_process_is_replaced(self):
        with Listener('jms', self.config, {'operation': 'receive_message', 'destination': 'q', 'receiveTimeout': 500}) as listener:
            for number in range(3):
                (self.broker / 'queue' / f'{number}.msg').write_text(f'a{number}')
                wait_until(lambda: len(listener.completed()) > number, 40)
                for child in self.children():
                    child.kill()
        self.assertEqual(listener.completed(), ['a0', 'a1', 'a2'])

    def test_a_wrong_password_is_reported_and_works_after_it_was_corrected(self):
        self.flag('refuse')
        with Listener('jms', self.config, {'operation': 'receive_message', 'destination': 'q', 'receiveTimeout': 500}) as listener:
            wait_until(lambda: listener.lines('refused the credentials'), 40)
            self.flag('refuse', False)
            (self.broker / 'queue' / '1.msg').write_text('later')
            wait_until(lambda: listener.completed(), 40)

    def test_jms_sender_connects_again_before_the_next_message(self):
        send = lambda body: java_bridge.execute_jms(self.config, 'send', 'q', body)
        send('0')
        for number in range(1, max(3, CYCLES // 4)):
            process = self.children()
            self.restart()
            wait_until(lambda: not self.children())
            send(str(number))
            self.assertTrue(process)
        sent = (self.broker / 'sent').read_text().split()
        self.assertEqual(sent, [str(number) for number in range(len(sent))])

    def test_a_message_that_meets_the_end_of_the_sender_process_is_sent_once(self):
        send = lambda body: java_bridge.execute_jms(self.config, 'send', 'q', body)
        send('0')
        for number in range(1, 4):  # the process has ended but the operating system does not say so yet
            self.restart()
            [entry] = java_bridge._jms_senders.values()
            worker = entry['worker']
            wait_until(lambda: worker._ended)
            poll, answers = worker.process.poll, [None, None]
            with patch.object(worker.process, 'poll', lambda: answers.pop() if answers else poll()):
                send(str(number))
            self.assertFalse(answers)
        delivered, failed = ['0', '1', '2', '3'], 0
        for number in range(4, 4 + CYCLES):  # at any moment of the loss
            self.restart()
            time.sleep(random.random() * .06)
            try:
                send(str(number))
                delivered.append(str(number))
            except java_bridge.JavaBridgeError as error:  # the provider refused a message in work: reported, not repeated
                self.assertIn('connection is closed', str(error))
                failed += 1
        self.assertEqual((self.broker / 'sent').read_text().split(), delivered)
        self.assertGreater(len(delivered), failed)

    def sap_config(self):
        return {'mode': 'external', 'operation': 'idoc_listener', 'programId': 'MINA', 'gatewayHost': 'sap', 'gatewayService': 'sapgw00', 'tidManagement': 'disabled',
                'applicationServer': 'sap', 'driverDirectory': str(self.classes)}

    def test_sap_listener_shows_when_the_gateway_is_gone_and_back(self):
        adapter, seen = sap.sap_adapter, []
        self.assertEqual(adapter._listener_values(self.sap_config())['jco.server.max_startup_delay'], 30)

        async def check():
            try:
                output = await asyncio.wait_for(adapter.receive_idoc(self.sap_config()), 40)
                self.assertTrue(output['listening'])
                for state in ('lost', 'connected') * 3:
                    self.flag('gateway-down', state == 'lost')
                    while output.get('gatewayState') != state:
                        output = await asyncio.wait_for(adapter.receive_idoc(self.sap_config()), 20)
                        seen.append(output)
            finally:
                adapter.stop_listener(self.sap_config())
        asyncio.run(check())
        errors = [detail for output in seen for detail in output['jcoDiagnostics'] if detail.get('error')]
        self.assertLessEqual(len(errors), 3)  # not one for each attempt of JCo

    def test_a_stale_sap_connection_is_replaced_before_the_call(self):
        worker = java_bridge.start_sap_worker(self.sap_config(), {'destinationName': 'd'})
        self.addCleanup(worker.close)
        call = lambda: worker.request('call', {'functionName': 'Z'})
        call()
        self.flag('stale')
        with self.assertRaises(java_bridge.JavaBridgeError):
            call()  # it was in use a moment ago: reported and never repeated
        call()
        time.sleep(10.5)
        self.flag('stale')
        call()
        self.assertEqual((self.broker / 'calls').read_text(), 'xxx')


class EngineTests(ReconnectTests):
    """The exported engine in its own process."""

    def test_status_logs_and_stop_of_a_reconnecting_starter(self):
        project = {'id': 'engine', 'name': 'Engine', 'resources': [], 'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [], 'activities': [
            {'id': 'poll', 'name': 'Orders', 'type': 'file', 'config': {'operation': 'poll'}}, {'id': 'end', 'name': 'End', 'type': 'end', 'config': {}}],
            'transitions': [{'id': 't', 'source': 'poll', 'target': 'end'}]}]}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for name, body in engine_python_files(project, {'local': []}).items():
                path = Path(folder, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            result = subprocess.run([sys.executable, '-W', 'ignore', '-c', '''
import asyncio, logging, sys, time
from unittest.mock import patch
from application import main as m
logging.basicConfig(level=logging.INFO, stream=sys.stdout, format='%(levelname)s %(message)s')
async def check():
    project = m.prepare('local'); task = project.tasks[0]; down = [True]
    async def receive(event, context):
        if down[0]: raise ConnectionError('server is gone')
        return {'received': False}
    with patch.object(m.RUNTIME, 'execute_with_policy', receive):
        job = asyncio.create_task(m._receive_forever(project, task, task.activities[0], 'local'))
        await asyncio.sleep(1)
        assert m._health()['startersRetrying'] == 1 and m._health()['status'] != 'stopping', m._health()
        state = m.OPS.status()['starters'][task.id]
        assert state['waitingFor'] == 'reconnecting' and state['inFlight'] == 0, state
        down[0] = False
        await asyncio.sleep(1)
        assert m._health()['startersRetrying'] == 0 and m.OPS.status()['starters'][task.id]['waitingFor'] is None
        m_link = m.OPS._starters[task.id].link
        down[0] = True; await asyncio.sleep(2.5)
        started = time.monotonic(); job.cancel(); await asyncio.gather(job, return_exceptions=True)
        assert time.monotonic() - started < 1
asyncio.run(check())
'''], cwd=folder, capture_output=True, text=True, timeout=60, env={**os.environ, 'PYTHONPATH': folder})
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        self.assertEqual(result.stdout.count('ERROR Orders listener error; reconnecting in'), 2, result.stdout)
        self.assertEqual(result.stdout.count('INFO Orders listener is connected again after'), 1, result.stdout)
        self.assertNotIn('Traceback', result.stdout)

    def test_a_folder_on_a_network_share_that_was_gone_reports_each_file_once(self):
        with tempfile.TemporaryDirectory() as folder:
            share, hidden = Path(folder, 'share'), Path(folder, 'hidden')
            share.mkdir()
            names = []

            async def run(task, output, *_args, **_kwargs):
                names.extend(item['fileName'] for item in output['files'])
                return type('Result', (), {'status': 'completed', 'logs': [], 'model_dump': lambda self, **_k: {}})()
            with Listener('file', {}, {'operation': 'poll', 'path': str(share), 'pattern': '*', 'pollInterval': .1, 'includeExisting': True}) as listener:
                listener.runtime.run = run
                time.sleep(.5)
                for number in range(5):
                    (share / f'{number}.txt').write_text('x')
                    wait_until(lambda: len(names) > number)
                    for _ in range(100):
                        try:
                            share.rename(hidden)
                            break
                        except PermissionError:  # the poller is reading it
                            time.sleep(.01)
                    time.sleep(.5)
                    hidden.rename(share)
                time.sleep(1)
            self.assertTrue(listener.lines('Poll directory does not exist') and listener.lines('connected again'))
            self.assertEqual(names, [f'{number}.txt' for number in range(5)])


if __name__ == '__main__':
    logging.basicConfig()
    unittest.main()
