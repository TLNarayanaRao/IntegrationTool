"""--check-connections and --show-config of an exported Python application."""
import json
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from app.models import Project
from app.raw_python_support import connection_probe as cp
from app.raw_python_support.connection_probe import MASK, Unresolved, endpoints, masked, probe
from backend.tests.test_cp_engine_hooks import archive, clean_environment, task


def places(kind, config, **options):
    return [(item['host'], item['port'], item['tls']) for item in endpoints(kind, config, **options)]


class EndpointTests(unittest.TestCase):
    def skipped(self, kind, config, text=''):
        with self.assertRaises(Unresolved) as caught:
            endpoints(kind, config)
        self.assertIn(text, str(caught.exception))

    def test_http(self):
        for url, expected in (('https://api.test/v1', ('api.test', 443, True)), ('http://api.test', ('api.test', 80, False)),
                              ('https://api.test:8443/x?y=1', ('api.test', 8443, True)), ('http://[::1]:81/', ('::1', 81, False)),
                              ('https://user:pa@api.test', ('api.test', 443, True))):
            with self.subTest(url):
                self.assertEqual(places('http', {'baseUrl': url}), [expected])

    def test_http_from_host_and_port(self):
        self.assertEqual(places('http', {'host': 'h', 'port': 8080, 'scheme': 'http'}), [('h', 8080, False)])
        self.assertEqual(places('http', {'host': 'h', 'tlsEnabled': 'true'}), [('h', 443, True)])

    def test_a_proxy_is_checked_instead_of_the_server(self):
        self.assertEqual(places('http', {'baseUrl': 'https://far.test', 'proxyHost': 'px', 'proxyPort': 3128}), [('px', 3128, False)])
        self.assertEqual(places('http', {'baseUrl': 'https://far.test', 'proxyUrl': 'http://u:p@px:81'}), [('px', 81, False)])

    def test_databases(self):
        for config, expected in (
                ({'driver': 'postgresql', 'host': 'db'}, ('db', 5432, False)), ({'driver': 'mysql', 'host': 'db', 'port': '3307'}, ('db', 3307, False)),
                ({'driver': 'oracle', 'url': 'jdbc:oracle:thin:@//ora:1522/SVC'}, ('ora', 1522, False)),
                ({'driver': 'oracle', 'url': 'jdbc:oracle:thin:@ora:1523:SID'}, ('ora', 1523, False)),
                ({'driver': 'oracle', 'url': 'jdbc:oracle:thin:@ora/SVC'}, ('ora', 1521, False)),
                ({'driver': 'sqlserver', 'url': 'jdbc:sqlserver://ms:1434;databaseName=x'}, ('ms', 1434, False)),
                ({'driver': 'sqlserver', 'url': 'jdbc:sqlserver://ms\\ONE;databaseName=x;portNumber=1500'}, ('ms', 1500, False)),
                ({'driver': 'postgresql', 'url': 'jdbc:postgresql://pg/app?ssl=true'}, ('pg', 5432, False)),
                ({'driver': 'db2', 'url': 'jdbc:db2://z:446/LOC'}, ('z', 446, False)),
                ({'driver': 'databricks', 'serverHostname': 'adb.test'}, ('adb.test', 443, True))):
            with self.subTest(config):
                self.assertEqual(places('jdbc', config), [expected])

    def test_an_oracle_descriptor_lists_every_address(self):
        url = 'jdbc:oracle:thin:@(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=a)(PORT=1521))(ADDRESS=(PROTOCOL=TCP)(HOST = b)(PORT = 1522)))'
        self.assertEqual(places('jdbc', {'driver': 'oracle', 'url': url}), [('a', 1521, False), ('b', 1522, False)])

    def test_local_and_missing_databases(self):
        self.skipped('jdbc', {'driver': 'sqlite', 'url': 'orders.db'}, 'local file')
        self.skipped('jdbc', {'url': 'jdbc:sqlite:orders.db'}, 'local file')
        self.skipped('jdbc', {'driver': 'postgresql'}, 'No database host')
        self.skipped('jdbc', {'driver': 'postgresql', 'mode': 'memory', 'host': 'x'}, 'memory')

    def test_kafka(self):
        found = endpoints('kafka', {'bootstrapServers': 'a:9093, b', 'securityProtocol': 'SASL_SSL', 'schemaRegistryUrl': 'https://sr.test:8081'})
        self.assertEqual([(item['host'], item['port'], item['tls'], item['role']) for item in found],
                         [('a', 9093, True, 'broker'), ('b', 9092, True, 'broker'), ('sr.test', 8081, True, 'schema registry')])
        self.skipped('kafka', {'bootstrapServers': ' '}, 'No broker')

    def test_jms(self):
        self.assertEqual(places('ems', {'serverUrl': 'tcp://a:7222,tcp://b:7224'}), [('a', 7222, False), ('b', 7224, False)])
        self.assertEqual(places('ems', {'serverUrl': 'ssl://a:7243'}), [('a', 7243, False)])
        self.assertEqual(places('jms', {'provider': 'ActiveMQ', 'serverUrl': 'failover:(tcp://a:61616,tcp://b:61616)?randomize=false'}),
                         [('a', 61616, False), ('b', 61616, False)])
        self.assertEqual(places('jms', {'provider': 'JBoss EAP 7', 'serverUrl': 'x', 'jndiProviderUrl': 'http-remoting://eap:8080'}), [('eap', 8080, False)])
        self.skipped('jms', {'serverUrl': 'vm://localhost'}, 'inside')

    def test_amqp(self):
        self.assertEqual(places('amqp', {'hostPort': 'mq'}), [('mq', 5672, False)])
        self.assertEqual(places('amqp', {'hostPort': 'mq:5555', 'sslEnabled': 'true'}), [('mq', 5555, True)])
        self.assertEqual(places('amqp', {'connectionString': 'Endpoint=sb://ns.servicebus.windows.net/;SharedAccessKeyName=n;SharedAccessKey=k='}),
                         [('ns.servicebus.windows.net', 5671, True)])

    def test_sap(self):
        self.assertEqual(places('sap', {'applicationServerHost': 's', 'systemNumber': '1'}), [('s', 3301, False)])
        both = {'applicationServerHost': 's', 'systemNumber': '00', 'gatewayHost': 'g', 'gatewayService': 'sapgw07'}
        self.assertEqual(places('sap', both), [('s', 3300, False)])
        self.assertEqual(places('sap', both, listens=True), [('s', 3300, False), ('g', 3307, False)])
        self.assertEqual(places('sap', {**both, 'sapRouter': '/H/router/S/3298/H/inner'}), [('router', 3298, False)])
        self.assertEqual(places('sap', {'messageServerHost': 'm'}), [('m', 3600, False)])
        self.skipped('sap', {}, 'No SAP server')
        self.skipped('sap', {'applicationServerHost': 's', 'systemNumber': 'AB'}, 'two digits')

    def test_mail_directory_and_files(self):
        for kind, config, expected in (
                ('smtp', {'host': 'm'}, ('m', 587, False)), ('smtp', {'host': 'm', 'security': 'ssl'}, ('m', 465, True)),
                ('smtp', {'host': 'm', 'security': 'none', 'port': 2525}, ('m', 2525, False)), ('imap', {'host': 'm'}, ('m', 993, True)),
                ('imap', {'host': 'm', 'security': 'starttls'}, ('m', 143, False)), ('ldap', {'url': 'ldaps://d'}, ('d', 636, True)),
                ('ldap', {'url': 'ldap://d:1389'}, ('d', 1389, False)), ('ftp', {'host': 'f'}, ('f', 21, False)),
                ('ftp', {'host': 'f', 'implicitTls': 'true'}, ('f', 990, True)), ('sftp', {'host': 'f'}, ('f', 22, False)),
                ('pubsub', {'emulatorHost': 'localhost:8085'}, ('localhost', 8085, False)), ('pubsub', {}, ('pubsub.googleapis.com', 443, True)),
                ('snowflake', {'account': 'AB-C'}, ('ab-c.snowflakecomputing.com', 443, True)),
                ('snowflake', {'account': 'https://ab.snowflakecomputing.com/'}, ('ab.snowflakecomputing.com', 443, True)),
                ('trading_partner', {'endpointUrl': 'https://p.test/as2'}, ('p.test', 443, True))):
            with self.subTest(kind=kind, config=config):
                self.assertEqual(places(kind, config), [expected])

    def test_what_cannot_be_checked_says_why(self):
        self.skipped('sap_tid', {'storageFile': 'x'}, 'no network')
        self.skipped('http', {'baseUrl': 'https://${input.host}/'}, 'before a task runs')
        self.skipped('sftp', {'host': 'h', 'port': 'ssh'}, 'not a number')
        self.skipped('sftp', {'host': 'h', 'port': 70000}, '65535')
        self.skipped('ldap', {}, 'No LDAP')
        self.skipped('http', {}, 'No base URL')

    def test_a_password_in_an_address_never_reaches_the_result(self):
        for kind, config in (('http', {'baseUrl': 'https://u:hush@h'}), ('jdbc', {'driver': 'postgresql', 'url': 'postgresql://u:hush@h/db'}),
                             ('amqp', {'hostPort': 'amqp://u:hush@h:5672/v'})):
            with self.subTest(kind):
                self.assertNotIn('hush', repr(endpoints(kind, config)))
                self.assertEqual(endpoints(kind, config)[0]['host'], 'h')


class ProbeTests(unittest.TestCase):
    def listener(self, reply=None):
        server = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(server.close)

        def serve():
            while True:
                try:
                    client, _ = server.accept()
                except OSError:
                    return
                with client:
                    if reply:
                        client.recv(4096)
                        client.sendall(reply)
        threading.Thread(target=serve, daemon=True).start()
        return server.getsockname()[1]

    def test_an_open_port(self):
        result = probe({'role': 'server', 'host': '127.0.0.1', 'port': self.listener(), 'tls': False}, 3)
        self.assertEqual(result['status'], 'reachable')
        self.assertGreaterEqual(result['connectMs'], 0)

    def test_a_closed_port(self):
        with socket.create_server(('127.0.0.1', 0)) as guard:
            port = guard.getsockname()[1]
        self.assertIn(probe({'role': 'server', 'host': '127.0.0.1', 'port': port, 'tls': False}, 3)['status'], ('refused', 'timed_out'))

    def test_an_unknown_host(self):
        self.assertEqual(probe({'role': 'server', 'host': 'no-such-host.invalid', 'port': 1, 'tls': False}, 3)['status'], 'unknown_host')
        self.assertEqual(probe({'role': 'server', 'host': 'a' * 70 + '.test', 'port': 1, 'tls': False}, 3)['status'], 'unknown_host')

    def test_a_plain_server_where_tls_is_expected(self):
        port = self.listener(b'HTTP/1.1 400 Bad Request\r\n\r\n')
        self.assertEqual(probe({'role': 'server', 'host': '127.0.0.1', 'port': port, 'tls': True}, 3)['status'], 'tls_failed')

    def test_an_untrusted_certificate(self):
        original = cp._certificate
        self.addCleanup(setattr, cp, '_certificate', original)

        def reject(*_):
            error = ssl.SSLCertVerificationError(1, 'rejected')
            error.verify_message = 'self-signed certificate'
            raise error
        cp._certificate = reject
        result = probe({'role': 'server', 'host': '127.0.0.1', 'port': self.listener(), 'tls': True}, 3)
        self.assertEqual((result['status'], result['message']), ('certificate_rejected', 'self-signed certificate'))


class ReportTests(unittest.TestCase):
    def project(self, resources, activities, kind='subtask'):
        steps = [(f'a{index}', type_, config) for index, (type_, config) in enumerate(activities)]
        return Project.model_validate({'id': 'p', 'name': 'P', 'tasks': [task('t', [('start', 'start', {}), *steps, ('end', 'end', {})], kind)],
                                       'resources': resources})

    def check(self, project, answers, properties=None, event=lambda task: None):
        sys.modules.setdefault('app.raw_python_support.engine', NS())
        import app.mapper
        sys.modules['app.raw_python_support.engine.mapper'] = app.mapper
        self.addCleanup(sys.modules.pop, 'app.raw_python_support.engine.mapper', None)
        self.addCleanup(sys.modules.pop, 'app.raw_python_support.engine', None)
        self.asked = []

        def prober(target, timeout, *, ca_file, verify):
            self.asked.append((target['host'], timeout, ca_file, verify))
            return {'role': target['role'], 'host': target['host'], 'port': target['port'], 'status': answers.get(target['host'], 'refused')}
        return cp.check_connections(project, properties or {}, event, timeout=2, prober=prober)

    def test_one_broker_of_several_is_enough(self):
        project = self.project([{'id': 'k', 'type': 'kafka', 'name': 'Bus', 'config': {'bootstrapServers': 'a:1,b:1'}}], [('kafka', {'resourceId': 'k'})])
        report = self.check(project, {'a': 'reachable'})
        self.assertEqual((report['connections'][0]['status'], report['ready']), ('degraded', True))
        self.assertEqual(self.check(project, {'a': 'reachable', 'b': 'reachable'})['connections'][0]['status'], 'reachable')
        self.assertFalse(self.check(project, {})['ready'])

    def test_a_schema_registry_is_not_covered_by_a_broker(self):
        project = self.project([{'id': 'k', 'type': 'kafka', 'name': 'Bus', 'config': {'bootstrapServers': 'a:1', 'schemaRegistryUrl': 'http://sr'}}],
                               [('kafka', {'resourceId': 'k'})])
        self.assertEqual(self.check(project, {'a': 'reachable'})['connections'][0]['status'], 'unreachable')

    def test_properties_choose_the_server_and_the_connection(self):
        project = self.project([{'id': 'one', 'type': 'sftp', 'name': 'One', 'config': {'host': '${properties.host}'}},
                                {'id': 'two', 'type': 'sftp', 'name': 'Two', 'config': {'host': 'unused'}}], [('sftp', {'resourceId': '${properties.which}'})])
        report = self.check(project, {'files.test': 'reachable'}, {'host': 'files.test', 'which': 'one'})
        self.assertEqual([row['status'] for row in report['connections']], ['reachable', 'skipped'])
        self.assertEqual([item[0] for item in self.asked], ['files.test'])
        self.assertEqual(report['connections'][0]['usedBy'], ['t'])

    def test_the_trust_settings_of_the_connection_are_used(self):
        project = self.project([{'id': 'h', 'type': 'http', 'name': 'H', 'config': {'baseUrl': 'https://h', 'verifyTls': 'false'}},
                                {'id': 'l', 'type': 'ldap', 'name': 'L', 'config': {'url': 'ldaps://l', 'caFile': 'ca.pem'}}],
                               [('http', {'resourceId': 'h'}), ('basic', {'operation': 'ldap_search', 'resourceId': 'l'})])
        self.check(project, {})
        self.assertEqual(sorted(self.asked), [('h', 2, None, False), ('l', 2, 'ca.pem', True)])

    def test_a_listener_is_not_called_by_its_own_application(self):
        project = self.project([{'id': 'h', 'type': 'http', 'name': 'H', 'config': {'host': 'localhost', 'port': 8080, 'connectorMode': 'both'}}],
                               [('http_listener', {'resourceId': 'h'}), ('http_response', {'resourceId': 'h'})], 'starter')
        report = self.check(project, {})
        self.assertEqual((report['connections'][0]['status'], self.asked, report['ready']), ('skipped', [], True))

    def test_a_connection_used_through_another_one(self):
        project = self.project([{'id': 'd', 'type': 'ldap', 'name': 'D', 'config': {'url': 'ldap://d'}},
                                {'id': 'h', 'type': 'http', 'name': 'H', 'config': {'baseUrl': 'http://h', 'ldapResourceId': 'd'}}], [('http', {'resourceId': 'h'})])
        self.assertEqual(self.check(project, {'d': 'reachable', 'h': 'reachable'})['reachable'], 2)

    def test_no_connections(self):
        report = self.check(self.project([], []), {})
        self.assertEqual((report['ready'], report['connections']), (True, []))


class MaskTests(unittest.TestCase):
    def test_secrets(self):
        for key in ('password', 'bindPassword', 'clientSecret', 'accessToken', 'serviceAccountJson', 'connectionString', 'sharedAccessKey', 'privateKeyPassphrase'):
            with self.subTest(key):
                self.assertEqual(masked(key, 'hush'), MASK)

    def test_what_is_not_secret(self):
        self.assertEqual(masked('host', 'h'), 'h')
        self.assertEqual(masked('password', ''), '')
        self.assertEqual(masked('password', '${properties.db.password}'), '${properties.db.password}')
        self.assertEqual(masked('port', 0), 0)

    def test_urls_and_nested_values(self):
        self.assertEqual(masked('url', 'amqp://u:hush@h/v'), f'amqp://{MASK}@h/v')
        self.assertEqual(masked('url', 'jdbc:sqlserver://h;user=x;password=hush;encrypt=true'), f'jdbc:sqlserver://h;user=x;password={MASK};encrypt=true')
        self.assertEqual(masked('headers', {'token': 'hush', 'list': ['a']}), {'token': MASK, 'list': ['a']})


class CommandLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        cls.server = socket.create_server(('127.0.0.1', 0))
        cls.addClassCleanup(cls.server.close)
        cls.port = cls.server.getsockname()[1]
        project = Project.model_validate({'id': 'p', 'name': 'P', 'resources': [
            {'id': 'files', 'type': 'sftp', 'name': 'Files', 'config': {'host': '${properties.sftp.host}', 'port': '${properties.sftp.port}',
                                                                      'username': 'u', 'password': 'packaged-pass'}},
            {'id': 'spare', 'type': 'sftp', 'name': 'Spare', 'config': {'host': 'never.invalid'}}],
            'tasks': [task('copy', [('start', 'start', {}), ('list', 'sftp', {'operation': 'list', 'resourceId': 'files'}), ('end', 'end', {})])],
            'properties': {'local': []}})
        cls.package = Path(cls.folder.name, 'app.pympkg')
        import zipfile
        from app.raw_python import engine_python_files
        rows = [{'key': 'sftp.host', 'value': '127.0.0.1', 'data_type': 'string'}, {'key': 'sftp.port', 'value': cls.port, 'data_type': 'integer'},
                {'key': 'pin', 'value': 'packaged-pin', 'data_type': 'password'}]
        with zipfile.ZipFile(cls.package, 'w') as output:
            for path, data in engine_python_files(project.model_dump(), {'local': rows}).items():
                output.writestr(path, data)

    def run_app(self, *options, **environment):
        result = subprocess.run([sys.executable, str(self.package), *options], cwd=self.folder.name, capture_output=True, text=True,
                                encoding='utf-8', timeout=60, env=clean_environment(**environment))
        self.assertNotIn('packaged-pass', result.stdout + result.stderr)
        self.assertNotIn('packaged-pin', result.stdout + result.stderr)
        return result

    def test_connections_are_checked(self):
        result = self.run_app('--check-connections')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = {row['id']: row for row in json.loads(result.stdout)['connections']}
        self.assertEqual(rows['files']['endpoints'][0]['port'], self.port)
        self.assertEqual((rows['files']['status'], rows['spare']['status']), ('reachable', 'skipped'))

    def test_an_override_moves_the_check(self):
        result = self.run_app('--check-connections', '--timeout-seconds', '2', **{'MINA_PROP_sftp.host': 'no-such-host.invalid'})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)['connections'][0]['endpoints'][0]['status'], 'unknown_host')

    def test_the_configuration_names_its_sources(self):
        result = self.run_app('--show-config', MINA_SECRET_VALUES=json.dumps({'pin': 'new-pin', 'resources.files.config.password': 'new-pass', 'typo.key': 'x'}),
                              **{'MINA_PROP_sftp.host': 'other', 'MINA_PROP_sftp.hots': 'x'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('new-p', result.stdout)
        report = json.loads(result.stdout)
        rows = {row['key']: row for row in report['properties']}
        self.assertEqual((rows['sftp.host']['value'], rows['sftp.host']['source'], rows['sftp.host']['packagedValue']), ('other', 'environment', '127.0.0.1'))
        self.assertEqual((rows['sftp.port']['value'], rows['sftp.port']['source']), (self.port, 'packaged'))
        self.assertEqual((rows['pin']['value'], rows['pin']['source']), (MASK, 'secret'))
        files = report['connections'][0]
        self.assertEqual((files['config']['password'], files['overridden']), (MASK, {'password': 'secret'}))
        self.assertEqual([name.casefold() for name in report['unusedOverrides']], ['mina_prop_sftp.hots', 'typo.key'])

    def test_options_are_validated(self):
        for options in (('--check-connections', '--show-config'), ('--check-connections', '--timeout-seconds', '0'), ('--show-config', '--task', 'copy')):
            with self.subTest(options):
                self.assertEqual(self.run_app(*options).returncode, 2)
        self.assertIn('--check-connections', self.run_app('--help').stdout)

    def test_an_unknown_environment(self):
        self.assertEqual(self.run_app('--show-config', '--environment', 'moon').returncode, 2)


if __name__ == '__main__':
    unittest.main()
