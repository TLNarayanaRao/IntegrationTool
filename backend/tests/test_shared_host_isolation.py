"""Isolation between developers who run MINA Studio side by side on one shared host."""
import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import java_bridge
from app.http_server import bind_exclusive, default_listener_host
from app.http_transport import HTTPFault

BACKEND = Path(__file__).resolve().parents[1]


class SharedDriverFolders(unittest.TestCase):
    def test_user_writable_shared_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as root:
            shared = Path(root).resolve()
            (shared / 'drivers' / 'jdbc').mkdir(parents=True)
            (shared / 'drivers' / 'jdbc' / 'planted.jar').write_bytes(b'PK')
            with patch.object(java_bridge, '_shared_driver_roots', return_value=[shared]), \
                    patch.dict(os.environ, {'MINA_TRUST_SHARED_DRIVER_FOLDERS': ''}):
                if os.name != 'nt' and os.geteuid() == 0:
                    self.skipTest('root owns every folder it creates')
                with self.assertRaises(java_bridge.JavaBridgeError) as caught:
                    java_bridge._check_shared_driver_folder(shared / 'drivers' / 'jdbc')
                self.assertIn('shared by every user', str(caught.exception))
                self.assertIn('secure-driver-folders.ps1', str(caught.exception))
                # An administrator's explicit opt-out for single-user machines.
                with patch.dict(os.environ, {'MINA_TRUST_SHARED_DRIVER_FOLDERS': '1'}):
                    java_bridge._check_shared_driver_folder(shared / 'drivers' / 'jdbc')

    def test_private_and_configured_folders_are_not_checked(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(java_bridge, '_shared_driver_roots', return_value=[Path(root, 'elsewhere').resolve()]):
                java_bridge._check_shared_driver_folder(Path(root).resolve())

    @unittest.skipUnless(os.name == 'nt', 'Windows access control lists')
    def test_windows_system_folder_is_trusted(self):
        self.assertIsNone(java_bridge._windows_untrusted_writer(Path(os.environ['WINDIR']) / 'System32'))
        self.assertIsNotNone(java_bridge._windows_untrusted_writer(Path(tempfile.gettempdir())))


class MachineWideListenerLock(unittest.TestCase):
    def test_second_owner_of_a_program_id_is_refused_until_release(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(java_bridge.MachineListenerLock, 'folder', return_value=Path(folder)):
            first = java_bridge.MachineListenerLock.acquire('sap-gw:3300-PROG', "SAP program ID 'PROG'")
            self.assertIsNotNone(first)
            with self.assertRaises(java_bridge.JavaBridgeError) as caught:
                java_bridge.MachineListenerLock.acquire('sap-gw:3300-PROG', "SAP program ID 'PROG'")
            self.assertIn('another MINA Studio on this machine', str(caught.exception))
            other = java_bridge.MachineListenerLock.acquire('sap-gw:3300-OTHER', "SAP program ID 'OTHER'")
            first.release()
            again = java_bridge.MachineListenerLock.acquire('sap-gw:3300-PROG', "SAP program ID 'PROG'")
            again.release()
            other.release()

    def test_instances_may_share_a_program_id_only_when_asked(self):
        class Started(Exception): pass
        seen = []
        def popen(command, **_):
            seen.append(Path(command[-1]).read_text(encoding='utf-8'))
            raise Started
        values = {'jco.server.progid': 'PROG', 'jco.server.gwhost': 'gw', 'jco.server.gwserv': '3300'}
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(java_bridge.MachineListenerLock, 'folder', return_value=Path(folder)), \
                patch.object(java_bridge, '_classpath', return_value=('x', [])), \
                patch.object(java_bridge, '_java_environment', return_value={}), \
                patch.object(java_bridge, '_java_command', side_effect=lambda config, classpath, descriptor, **_: ['java', descriptor]), \
                patch.object(java_bridge.subprocess, 'Popen', side_effect=popen):
            owner = java_bridge.MachineListenerLock.acquire('sap-gw:3300-PROG', 'first instance')
            try:
                for setting in ('', '0'):
                    with patch.dict(os.environ, {'MINA_SAP_SHARED_PROGRAM_ID': setting}), self.assertRaises(java_bridge.JavaBridgeError):
                        java_bridge.start_sap_listener({}, values)
                with patch.dict(os.environ, {'MINA_SAP_SHARED_PROGRAM_ID': '1'}), self.assertRaises(Started):
                    java_bridge.start_sap_listener({}, values)
            finally:
                owner.release()
            self.assertEqual(len(seen), 1)
            self.assertIn('sharedProgramId=true', seen[0])  # the Java bridge skips its own lock too
            with patch.dict(os.environ, {'MINA_SAP_SHARED_PROGRAM_ID': ''}), self.assertRaises(Started):
                java_bridge.start_sap_listener({}, values)
            self.assertNotIn('sharedProgramId', seen[1])

    def test_missing_lock_folder_falls_back_to_the_bridge_lock(self):
        with patch.object(java_bridge.MachineListenerLock, 'folder', return_value=Path(tempfile.gettempdir(), 'missing-mina-locks', 'x')):
            if os.name == 'nt':
                self.assertIsNone(java_bridge.MachineListenerLock.acquire('sap-a-b', 'SAP'))


class ListenerPorts(unittest.TestCase):
    def test_port_used_by_another_process_is_a_clear_fault(self):
        first = bind_exclusive('127.0.0.1', 0)
        port = first.getsockname()[1]
        first.listen(1)
        try:
            with self.assertRaises(HTTPFault) as caught:
                bind_exclusive('127.0.0.1', port)
            self.assertIn(f'Port {port}', str(caught.exception))
            self.assertIn('another user', str(caught.exception))
            # A wildcard bind may not take over a port someone holds on loopback either.
            with self.assertRaises(HTTPFault):
                bind_exclusive('0.0.0.0', port)
        finally:
            first.close()

    def test_studio_listeners_default_to_loopback(self):
        with patch.dict(os.environ, {'MINA_DEFAULT_LISTENER_HOST': '127.0.0.1'}):
            self.assertEqual(default_listener_host(), '127.0.0.1')
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('MINA_DEFAULT_LISTENER_HOST', None)
            self.assertEqual(default_listener_host(), '0.0.0.0')  # Deployed applications listen on every interface.


class DesktopRuntimeAccess(unittest.TestCase):
    def test_api_schema_pages_need_the_desktop_credential(self):
        sys.path.insert(0, str(BACKEND))
        try:
            from run_sidecar import DesktopAccess
        finally:
            sys.path.remove(str(BACKEND))
        reached = []

        async def app(scope, receive, send):
            reached.append(scope['path'])
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'ok'})

        guarded = DesktopAccess(app, 'x' * 43)

        async def call(path, token=None):
            sent = []
            headers = [(b'x-mina-desktop-token', token.encode())] if token else []
            scope = {'type': 'http', 'path': path, 'headers': headers, 'method': 'GET'}

            async def receive():
                return {'type': 'http.request', 'body': b''}

            async def send(message):
                sent.append(message)
            await guarded(scope, receive, send)
            return sent[0]['status']

        for path in ('/openapi.json', '/docs', '/redoc', '/api/projects'):
            self.assertEqual(asyncio.run(call(path)), 403, path)
        self.assertEqual(asyncio.run(call('/openapi.json', 'x' * 43)), 200)
        self.assertEqual(asyncio.run(call('/index.html')), 200)  # The Studio page itself carries no data.


@unittest.skipUnless(os.name == 'nt', 'Windows job objects')
class RuntimeChildren(unittest.TestCase):
    def test_children_end_when_the_runtime_is_killed(self):
        script = textwrap.dedent(f"""
            import subprocess, sys, os
            sys.path.insert(0, {str(BACKEND)!r})
            import importlib.util
            spec = importlib.util.spec_from_file_location('sidecar_jobs', {str(BACKEND / 'run_sidecar.py')!r})
            source = open({str(BACKEND / 'run_sidecar.py')!r}, encoding='utf-8').read()
            start = source.index('def kill_children_with_runtime')
            end = source.index("if __name__ == '__main__':", start)
            namespace = {{'os': os}}
            exec(source[start:end], namespace)
            job = namespace['kill_children_with_runtime']()
            assert job, 'job object was not created'
            child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
            print(child.pid, flush=True)
            os._exit(3)  # Like a crash or Task Manager: no cleanup code runs.
        """)
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 3, result.stderr)
        pid = int(result.stdout.strip())
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _running(pid):
            time.sleep(0.1)
        self.assertFalse(_running(pid), 'the child outlived the runtime')


def _running(pid):
    import ctypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


class PubSubTrustBundle(unittest.TestCase):
    def test_bundle_is_written_to_the_users_own_folder(self):
        from app import google_pubsub
        with tempfile.TemporaryDirectory() as data:
            ca = Path(data, 'corporate.pem')
            ca.write_text('-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----\n')
            with patch.dict(os.environ, {'MINA_DATA_DIR': data}):
                first = google_pubsub._merged_ca_bundle(str(ca))
                self.assertTrue(Path(first).is_relative_to(Path(data)))
                Path(first).write_bytes(b'planted')  # A changed copy is rewritten, never trusted.
                again = google_pubsub._merged_ca_bundle(str(ca))
                self.assertEqual(first, again)
                self.assertIn(b'AAA', Path(again).read_bytes())


if __name__ == '__main__':
    unittest.main()
