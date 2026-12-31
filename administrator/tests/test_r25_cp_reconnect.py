"""The data-plane agent finds its Control Plane again without a restart (real HTTP servers)."""
import asyncio
import os
import socket
import ssl
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from administrator.agent import main as agent_main
from administrator.agent.main import PythonAgent, Settings


class ControlPlane:
    """Answers every request with an empty list of deployments and counts them."""

    def __init__(self, port=0, certificate=None):
        test = self
        self.calls = self.listings = self.broken = 0
        self.break_operations = False

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_args):
                pass

            def reply(self):
                self.rfile.read(int(self.headers.get('content-length') or 0))
                test.calls += 1
                test.listings += self.path.endswith('/agent/deployments')
                if test.break_operations and '/agent/ops/sync' in self.path:
                    test.broken += 1
                    self.close_connection = True  # no answer at all
                    return
                body = b'[]' if self.path.endswith('/agent/deployments') else b'{}'
                self.send_response(200)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = reply

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            connections = []

            def get_request(self):
                sock, address = super().get_request()
                self.connections.append(sock)
                return sock, address

            def handle_error(self, request, client_address):
                pass
        self.server = Server(('127.0.0.1', port), Handler)
        self.server.connections = []
        if certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        for sock in self.server.connections:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()


def certificate(folder, name):
    """A self-signed certificate for 127.0.0.1; returns (server file, CA text)."""
    import ipaddress
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), False)
            .add_extension(x509.BasicConstraints(True, None), True).sign(key, hashes.SHA256()))
    text = cert.public_bytes(serialization.Encoding.PEM)
    path = Path(folder, name + '.pem')
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()) + text)
    return path, text


class AgentReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def until(self, condition, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), deadline, 'Timed out waiting')
            await asyncio.sleep(.02)

    async def running(self, url, folder):
        agent = PythonAgent(Settings(url, 'agent-key', 'remote-host', state_dir=Path(folder), poll_seconds=.05))
        self.enterContext(patch.object(agent_main, 'MAX_RECONNECT_SECONDS', .3))
        task = asyncio.create_task(agent.run())

        async def end():
            started = time.monotonic()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.assertLess(time.monotonic() - started, 3)
            await agent.close()
        self.addAsyncCleanup(end)
        return agent

    async def test_a_control_plane_that_restarts_again_and_again(self):
        plane = ControlPlane()
        port = plane.port
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, self.assertLogs(agent_main.LOG, 'INFO') as logs:
            await self.running(f'http://127.0.0.1:{port}', folder)
            await self.until(lambda: plane.calls)
            threads = threading.active_count()
            lost = lambda: len([line for line in logs.output if 'reconciliation failed' in line])
            back = lambda: len([line for line in logs.output if 'reachable again after' in line])
            for number in range(6):
                await asyncio.to_thread(plane.stop)
                await self.until(lambda: lost() > number)
                await asyncio.sleep(number % 3 * .5)  # several failed attempts
                plane = ControlPlane(port)
                await self.until(lambda: back() > number)
            await asyncio.to_thread(plane.stop)
            self.assertLessEqual(threading.active_count(), threads + 6)
            await asyncio.sleep(5)
            self.assertLessEqual(lost(), 7)  # one for each outage, not one for each attempt
            self.assertFalse([line for line in logs.output if 'Traceback' in line])
            self.assertEqual(back(), 6)

    async def test_an_outage_that_starts_at_the_operations_sync_is_one_short_line(self):
        plane = ControlPlane()
        self.addCleanup(plane.stop)
        plane.break_operations = True
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, self.assertLogs(agent_main.LOG, 'INFO') as logs:
            await self.running(f'http://127.0.0.1:{plane.port}', folder)
            await self.until(lambda: plane.broken >= 5)
        self.assertGreaterEqual(plane.listings, 5)  # deployments are still looked after
        self.assertEqual(len([line for line in logs.output if 'operations sync failed' in line]), 1)
        self.assertFalse([line for line in logs.output if 'Traceback' in line])

    async def test_a_refused_certificate_after_a_restart_is_written_once_and_at_once(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, self.assertLogs(agent_main.LOG, 'INFO') as logs:
            agent = PythonAgent(Settings('http://127.0.0.1:1', 'agent-key', 'remote-host', state_dir=Path(folder), poll_seconds=.01))
            self.addAsyncCleanup(agent.close)
            errors = [httpx.ConnectError('All connection attempts failed')] * 3 + [httpx.ConnectError('[SSL: CERTIFICATE_VERIFY_FAILED] self-signed')] * 5
            with patch.object(agent_main, 'MAX_RECONNECT_SECONDS', .02), patch.object(agent, 'once', side_effect=[*errors, asyncio.CancelledError()]):
                with self.assertRaises(asyncio.CancelledError):
                    await agent.run()
        failed = [line for line in logs.output if 'reconciliation failed' in line]
        self.assertEqual(len(failed), 2, failed)
        self.assertIn('attempt 1,', failed[0])
        self.assertIn('attempt 4,', failed[1])
        self.assertIn('CERTIFICATE_VERIFY_FAILED', failed[1])

    async def test_a_renewed_ca_file_is_read_without_a_restart(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            first, first_ca = certificate(folder, 'first')
            second, second_ca = certificate(folder, 'second')
            bundle = Path(folder, 'ca.pem')
            bundle.write_bytes(first_ca)
            plane = ControlPlane(certificate=first)
            with patch.dict(os.environ, {'MINA_AGENT_CA_BUNDLE': str(bundle)}), self.assertLogs(agent_main.LOG, 'INFO') as logs:
                await self.running(f'https://127.0.0.1:{plane.port}', Path(folder, 'state'))
                await self.until(lambda: plane.calls)
                await asyncio.to_thread(plane.stop)
                plane = ControlPlane(plane.port, second)
                self.addCleanup(lambda: plane.stop())
                await self.until(lambda: any('CERTIFICATE_VERIFY_FAILED' in line for line in logs.output))
                self.assertEqual(plane.calls, 0)
                bundle.write_bytes(b'-----BEGIN CERTIFICATE-----\nhalf')  # being written
                os.utime(bundle, (1, 1))
                await self.until(lambda: any('MINA_AGENT_CA_BUNDLE cannot be read' in line for line in logs.output))
                bundle.write_bytes(second_ca)
                await self.until(lambda: plane.calls)


if __name__ == '__main__':
    unittest.main()
