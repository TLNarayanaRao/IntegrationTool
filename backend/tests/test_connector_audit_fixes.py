"""Regression tests for the 2026-12-18 audit fixes in AMQP, JDBC, SAP, JWKS, Java bridge and Kafka."""
import base64
import json
import sys
import threading
import time
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from app import amqp, http_policy, java_bridge
from app.java_bridge import JavaBridgeError, _escape_property, _protocol_message
from app.jdbc import JdbcAdapterError, _db2_connection_string, _mysql_ssl_options
from app.kafka_payload import encode_kafka_value
from app.sap import SapAdapter


class RabbitQueueDeclareTests(unittest.TestCase):
    def sdk(self):
        sdk = types.ModuleType('pika')
        sdk.BasicProperties = lambda **fields: fields
        closed = type('ChannelClosedByBroker', (Exception,), {'__init__': lambda self, code, text='': setattr(self, 'reply_code', code)})
        sdk.exceptions = types.SimpleNamespace(UnroutableError=type('U', (Exception,), {}), NackError=type('N', (Exception,), {}),
                                              ChannelClosedByBroker=closed)
        return sdk

    def test_existing_queue_is_checked_passively_and_not_redeclared(self):
        connection = MagicMock()
        channel = connection.channel.return_value
        with patch.dict(sys.modules, {'pika': self.sdk()}), patch.object(amqp, '_rabbit_connection', return_value=connection):
            amqp.send({'brokerType': 'RabbitMQ'}, {'queueName': 'orders', 'body': 'x', 'deliveryMode': 'Non-Persistent'})
        channel.queue_declare.assert_called_once_with(queue='orders', passive=True)

    def test_missing_queue_is_created_on_a_fresh_channel(self):
        sdk = self.sdk()
        connection = MagicMock()
        first, second = MagicMock(), MagicMock()
        connection.channel.side_effect = [first, second]
        first.queue_declare.side_effect = sdk.exceptions.ChannelClosedByBroker(404, 'NOT_FOUND')
        with patch.dict(sys.modules, {'pika': sdk}), patch.object(amqp, '_rabbit_connection', return_value=connection):
            amqp.send({'brokerType': 'RabbitMQ'}, {'queueName': 'orders', 'body': 'x'})
        second.queue_declare.assert_called_once_with(queue='orders', durable=True)
        second.basic_publish.assert_called_once()

    def test_declare_can_be_disabled(self):
        connection = MagicMock()
        with patch.dict(sys.modules, {'pika': self.sdk()}), patch.object(amqp, '_rabbit_connection', return_value=connection):
            amqp.send({'brokerType': 'RabbitMQ'}, {'queueName': 'orders', 'body': 'x', 'declareQueue': False})
        connection.channel.return_value.queue_declare.assert_not_called()


class ProtonSslTests(unittest.TestCase):
    def test_ca_and_client_certificate_are_applied(self):
        domain = MagicMock()
        domain_type = MagicMock(return_value=domain, MODE_CLIENT='client', VERIFY_PEER_NAME='verify-name')
        proton = types.ModuleType('proton'); proton.SSLDomain = domain_type
        utils = types.ModuleType('proton.utils'); utils.BlockingConnection = MagicMock()
        config = {'host': 'broker', 'sslEnabled': True, 'caFile': 'ca.pem', 'clientCertificateFile': 'c.pem',
                  'clientKeyFile': 'k.pem', 'clientKeyPassword': 'pw'}
        with patch.dict(sys.modules, {'proton': proton, 'proton.utils': utils}):
            amqp._proton_connection(config)
        domain.set_trusted_ca_db.assert_called_once_with('ca.pem')
        domain.set_peer_authentication.assert_called_once_with('verify-name', 'ca.pem')
        domain.set_credentials.assert_called_once_with('c.pem', 'k.pem', 'pw')
        self.assertIs(utils.BlockingConnection.call_args.kwargs['ssl_domain'], domain)
        self.assertTrue(utils.BlockingConnection.call_args.args[0].startswith('amqps://broker:'))

    def test_plain_connection_keeps_defaults(self):
        self.assertIsNone(amqp._proton_ssl_domain({'sslEnabled': False, 'caFile': 'ca.pem'}))
        self.assertIsNone(amqp._proton_ssl_domain({'sslEnabled': True}))


class JdbcConnectionStringTests(unittest.TestCase):
    def test_db2_values_are_quoted_and_timeout_added(self):
        value = _db2_connection_string({'url': 'jdbc:db2://db02:50001/inventory', 'username': 'mina',
                                        'password': 'p;ass}word', 'timeoutSeconds': 12})
        self.assertIn('PWD={p;ass}}word};', value)
        self.assertIn('UID=mina;', value)
        self.assertIn('ConnectTimeout=12;', value)
        self.assertNotIn('PWD=p;', value)
        native = _db2_connection_string({'url': 'DATABASE=x;HOSTNAME=h;PORT=1'})
        self.assertTrue(native.endswith('ConnectTimeout=30;'))
        explicit = 'DATABASE=x;ConnectTimeout=5;'
        self.assertEqual(_db2_connection_string({'url': explicit}), explicit)

    def test_mysql_ssl_modes(self):
        import ssl
        mode, options = _mysql_ssl_options({}, {})
        self.assertEqual(mode, 'PREFERRED')  # attempts TLS (unverified) instead of none
        self.assertIsInstance(options['ssl'], ssl.SSLContext)
        self.assertEqual(_mysql_ssl_options({'sslMode': 'disabled'}, {})[1], {'ssl_disabled': True})
        mode, options = _mysql_ssl_options({'sslCaFile': 'ca.pem'}, {})
        self.assertEqual(mode, 'VERIFY_IDENTITY')
        self.assertEqual(options, {'ssl_ca': 'ca.pem', 'ssl_verify_cert': True, 'ssl_verify_identity': True})
        mode, options = _mysql_ssl_options({}, {'sslMode': ['REQUIRED']})
        import ssl
        self.assertEqual(mode, 'REQUIRED')
        self.assertIsInstance(options['ssl'], ssl.SSLContext)
        self.assertEqual(_mysql_ssl_options({'mysqlSslMode': 'VERIFY_CA'}, {})[1]['ssl_verify_identity'], False)
        with self.assertRaises(JdbcAdapterError):
            _mysql_ssl_options({'sslMode': 'sometimes'}, {})

    def test_mysql_warns_when_connection_is_plaintext(self):
        pymysql = types.ModuleType('pymysql')
        pymysql.connect = Mock(return_value=types.SimpleNamespace(host='db', _sock=object()))
        from app import jdbc
        jdbc._MYSQL_PLAINTEXT_WARNED.clear()
        with patch.dict(sys.modules, {'pymysql': pymysql}), self.assertLogs('app.jdbc', 'WARNING') as logs:
            jdbc._connect_mysql({'host': 'db'})
            jdbc._connect_mysql({'host': 'db'})
        self.assertEqual(len(logs.records), 1)  # once per connection target

    def test_mysql_required_tls_refuses_plaintext(self):
        connection = types.SimpleNamespace(host='db', _sock=object(), close=Mock())
        pymysql = types.ModuleType('pymysql')
        pymysql.connect = Mock(return_value=connection)
        from app import jdbc
        for mode in ('REQUIRED', 'VERIFY_CA', 'VERIFY_IDENTITY'):
            with self.subTest(mode=mode), patch.dict(sys.modules, {'pymysql': pymysql}):
                with self.assertRaisesRegex(JdbcAdapterError, 'requires TLS'):
                    jdbc._connect_mysql({'host': 'db', 'sslMode': mode})
        self.assertEqual(connection.close.call_count, 3)


class FakeWorker:
    def __init__(self, delay=0.0, fail=None):
        self.process = Mock(); self.process.poll.return_value = None
        self.delay, self.fail, self.closed, self.calls = delay, fail, False, []

    def request(self, action, values=None, timeout=35):
        self.calls.append(dict(values or {}))
        if self.fail: raise self.fail
        return {'ok': True, 'exports': {}}

    def close(self): self.closed = True


class SapPoolAndTidTests(unittest.TestCase):
    cfg = {'client': '100', 'username': 'u', 'password': 'p', 'applicationServerHost': 'h', 'systemNumber': '00',
           'outboundWorkerCount': 1}

    def test_worker_start_does_not_hold_the_state_lock(self):
        adapter = SapAdapter()
        lock_free = []

        def start(cfg, values):
            probe = threading.Thread(target=lambda: lock_free.append(adapter._state_lock.acquire(timeout=1) and (adapter._state_lock.release() or True)))
            probe.start(); probe.join()
            return FakeWorker()

        with patch('app.sap.start_sap_worker', side_effect=start):
            adapter._jco_call(dict(self.cfg), 'STFC_CONNECTION')
        self.assertEqual(lock_free, [True])
        self.assertEqual(adapter._pool_starting, {})

    def test_timed_out_worker_is_evicted(self):
        adapter = SapAdapter()
        broken = FakeWorker(fail=JavaBridgeError('timed out'))
        healthy = FakeWorker()
        with patch('app.sap.start_sap_worker', side_effect=[broken, healthy]):
            with self.assertRaises(RuntimeError):
                adapter._jco_call(dict(self.cfg), 'STFC_CONNECTION')
            self.assertTrue(broken.closed)
            adapter._jco_call(dict(self.cfg), 'STFC_CONNECTION')
        self.assertEqual(len(healthy.calls), 1)

    def test_application_error_keeps_worker(self):
        adapter = SapAdapter()
        error = JavaBridgeError('function failed'); error.response = {'ok': False}
        worker = FakeWorker(fail=error)
        with patch('app.sap.start_sap_worker', return_value=worker):
            with self.assertRaises(RuntimeError):
                adapter._jco_call(dict(self.cfg), 'STFC_CONNECTION')
        self.assertFalse(worker.closed)

    def test_trfc_retry_of_the_same_message_reuses_its_tid(self):
        adapter = SapAdapter()
        worker = FakeWorker(fail=JavaBridgeError('timed out'))
        cfg = {**self.cfg, 'transactionProtocol': 'trfc', '_executionScope': 'job-1'}
        tables = {'IDOC_CONTROL_REC_40': [{'DOCNUM': '1'}]}
        with patch('app.sap.start_sap_worker', side_effect=lambda *a: worker):
            with self.assertRaises(RuntimeError) as failure:
                adapter._jco_call(dict(cfg), 'IDOC_INBOUND_ASYNCHRONOUS', {}, tables)
            first = worker.calls[-1]['tid']
            self.assertEqual(failure.exception.sap_tid, first)
            self.assertLessEqual(len(first), 24)
            worker.fail = None
            adapter._jco_call(dict(cfg), 'IDOC_INBOUND_ASYNCHRONOUS', {}, tables)
            self.assertEqual(worker.calls[-1]['tid'], first)
            adapter._jco_call(dict(cfg), 'IDOC_INBOUND_ASYNCHRONOUS', {}, tables)
            self.assertNotEqual(worker.calls[-1]['tid'], first)
            adapter._jco_call({**cfg, 'tid': 'ABC123'}, 'IDOC_INBOUND_ASYNCHRONOUS', {}, tables)
            self.assertEqual(worker.calls[-1]['tid'], 'ABC123')
            adapter._jco_call(dict(self.cfg), 'STFC_CONNECTION')
            self.assertNotIn('tid', worker.calls[-1])


class JwksLockTests(unittest.TestCase):
    def setUp(self):
        http_policy._JWKS.clear(); http_policy._JWKS_FETCH.clear()

    def test_jwks_fetch_runs_outside_the_global_lock_and_is_shared(self):
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
        jwk.update(kid='k1', alg='RS256', use='sig')
        token = jwt.encode({'sub': 'x'}, private, algorithm='RS256', headers={'kid': 'k1'})
        release, fetching, fetches = threading.Event(), threading.Event(), []

        @contextmanager
        def stream(*args, **kwargs):
            fetches.append(1); fetching.set(); release.wait(5)
            yield types.SimpleNamespace(raise_for_status=lambda: None, iter_bytes=lambda: [json.dumps({'keys': [jwk]}).encode()])

        cfg = {'jwtJwksUrl': 'https://idp.example.test/jwks', 'jwtAlgorithm': 'RS256'}
        results = []
        with patch('app.http_transport.client_for', return_value=types.SimpleNamespace(stream=stream)):
            workers = [threading.Thread(target=lambda: results.append(http_policy.jwks_key(cfg, token))) for _ in range(3)]
            for worker in workers: worker.start()
            self.assertTrue(fetching.wait(5))
            # The global policy lock stays available while the key endpoint is slow.
            self.assertTrue(http_policy._LOCK.acquire(timeout=1)); http_policy._LOCK.release()
            release.set()
            for worker in workers: worker.join(5)
        self.assertEqual(len(results), 3)
        self.assertEqual(len(fetches), 1)


class JavaBridgeTests(unittest.TestCase):
    def test_properties_escaping_preserves_separators_and_leading_space(self):
        self.assertEqual(_escape_property('  a=b:c'), '\\ \\ a\\=b\\:c')
        self.assertEqual(_escape_property('#x!\t\\\n'), '\\#x\\!\\t\\\\\\n')
        self.assertEqual(_escape_property(None), '')

    def test_protocol_parser_skips_vendor_noise(self):
        self.assertIsNone(_protocol_message('[JCo] trace line'))
        self.assertIsNone(_protocol_message('123'))
        self.assertEqual(_protocol_message('{"ok": true}\n'), {'ok': True})

    def test_worker_ignores_non_json_stdout(self):
        process = Mock()
        process.stdout.readline.side_effect = ['INFO vendor banner\n', json.dumps({'event': 'ready', 'ok': True}) + '\n',
                                               'more noise\n', '']
        process.stderr.readline.return_value = ''
        process.poll.return_value = None
        with self.assertLogs('app.java_bridge', 'WARNING'):
            worker = java_bridge.SapJcoWorker(process, Path('unused.properties'), [], startup_timeout=2)
            worker._stdout_thread.join(2)
        self.assertTrue(worker._responses.empty())

    def test_failed_begin_closes_the_jdbc_worker(self):
        worker = Mock(); worker.request.side_effect = JavaBridgeError('login failed'); worker.process.poll.return_value = None
        with patch.object(java_bridge, '_classpath', return_value=('cp', [])), \
             patch.object(java_bridge.subprocess, 'Popen'), \
             patch.object(java_bridge, 'SapJcoWorker', return_value=worker):
            with self.assertRaisesRegex(JavaBridgeError, 'login failed'):
                java_bridge.start_jdbc_worker({}, {'url': 'jdbc:x'}, 'oracle')
        worker.close.assert_called_once()
        worker.process.kill.assert_called_once()


class KafkaByteArrayTests(unittest.TestCase):
    def test_byte_array_requires_valid_base64(self):
        self.assertEqual(encode_kafka_value('AAE=', 'Byte Array'), b'\x00\x01')
        self.assertEqual(encode_kafka_value([0, 255], 'Byte Array'), b'\x00\xff')
        for bad in ('not base64!', 5, {'a': 1}, [256]):
            with self.subTest(bad=bad), self.assertRaisesRegex(Exception, 'Byte Array'):
                encode_kafka_value(bad, 'Byte Array')


if __name__ == '__main__':
    unittest.main()
