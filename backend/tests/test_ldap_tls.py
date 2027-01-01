"""LDAPS to a directory that is reached by its IP address, in Studio, the Control Plane and an export."""
import ssl
import tempfile
import threading
import unittest
from pathlib import Path

from ldap3 import NONE, Connection, Server
from ldap3.core.exceptions import LDAPException

from administrator.app import realms
from app.ldap_tls import ldap_tls
from tests.inventory_servers import Ldap, Tcp
from tests.test_trading_partner import identity

ROOT = Path(__file__).resolve().parents[2]


class LdapTls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        cls.authority, cls.stranger = identity(folder, 'ca', ca=True), identity(folder, 'other', ca=True)
        cls.port = cls.serve(identity(folder, 'server', issuer=cls.authority, tls_server=True))
        cls.nameless = cls.serve(identity(folder, 'nameless', issuer=cls.authority))

    @classmethod
    def serve(cls, certificate):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        server = Tcp(('127.0.0.1', 0), Ldap)
        server.handle_error = lambda *_: None  # a refused certificate ends the connection
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        return server.server_address[1]

    def bind(self, port, authority=None, host='127.0.0.1'):
        tls = ldap_tls(host, validate=ssl.CERT_REQUIRED, ca_certs_file=(authority or self.authority)[0])
        connection = Connection(Server('127.0.0.1', port, use_ssl=True, tls=tls, get_info=NONE, connect_timeout=5), 'cn=admin', 'p', receive_timeout=5)
        try:
            return connection.bind()
        finally:
            connection.unbind()

    def test_a_certificate_for_the_address_is_accepted(self):
        self.assertTrue(self.bind(self.port))

    def test_other_certificates_are_refused(self):
        cases = {'another address': (self.port, None, '127.0.0.2'), 'no address': (self.nameless,), 'unknown authority': (self.port, self.stranger)}
        for name, arguments in cases.items():
            with self.subTest(name), self.assertRaises(LDAPException):
                self.bind(*arguments)

    def test_control_plane_sign_in_uses_the_same_rule(self):
        realm = {'caFile': self.authority[0], 'timeoutSeconds': 5}
        connection = realms.default_connection(realm, f'ldaps://127.0.0.1:{self.port}', 'cn=admin', 'p')
        self.addCleanup(connection.unbind)
        self.assertTrue(connection.bound)
        with self.assertRaises(realms.DirectoryUnavailable):
            realms.default_connection(realm, f'ldaps://127.0.0.1:{self.nameless}', 'cn=admin', 'p')
        with self.assertRaises(realms.DirectoryUnavailable):
            realms.default_connection({**realm, 'caFile': self.stranger[0]}, f'ldaps://127.0.0.1:{self.port}', 'cn=admin', 'p')

    def test_both_products_have_the_same_file(self):
        self.assertEqual((ROOT / 'backend/app/ldap_tls.py').read_bytes(), (ROOT / 'administrator/app/ldap_tls.py').read_bytes())

    def test_an_exported_application_contains_it(self):
        from app.models import Project, SharedResource
        from tests.test_execution_parity_matrix import act, chain, export_files, task
        steps = [act('start', 'start'), act('l', 'basic', operation='ldap_search', resourceId='d', baseDn='dc=x', filter='(uid=1)'), act('end', 'end')]
        files = export_files(Project(id='p', name='P', active_environment='local', properties={'local': []}, tasks=[task('t', steps, chain('start', 'l', 'end'))],
                                     resources=[SharedResource(id='d', name='D', type='ldap', config={'url': 'ldaps://127.0.0.1'})]))
        self.assertIn('application/engine/ldap_tls.py', files)


class AiBuildTruncate(unittest.TestCase):
    def test_truncate_needs_its_statement(self):
        from app.ai_activity_catalog import setup_gaps
        resources = {'db': {'driver': 'sqlite', 'url': 'a.db'}}

        def gaps(operation, **config):
            return [key for key, _ in setup_gaps(None, {'type': 'jdbc', 'config': {'operation': operation, 'resourceId': 'db', **config}}, resources)]
        self.assertIn('sql', gaps('truncate'))
        self.assertNotIn('sql', gaps('truncate', sql='DELETE FROM t'))
        for operation in ('metadata', 'health_check'):
            self.assertNotIn('sql', gaps(operation))


if __name__ == '__main__':
    unittest.main()
