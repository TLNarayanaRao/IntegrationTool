import asyncio
import socket
import unittest
from unittest.mock import patch

import httpx

from app.main import app
from app.port_check import check_port


class PortCheckTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 52600))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=transport, base_url='http://127.0.0.1:8787',
        ))

    async def test_open_and_refused_loopback_port(self):
        received = asyncio.get_running_loop().create_future()

        async def accept(reader, writer):
            try:
                received.set_result(await reader.read())
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(accept, '127.0.0.1', 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            response = await self.client.post('/api/studio/port-check', json={'host': 'localhost', 'port': port})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['status'], 'reachable')
            self.assertEqual(response.json()['address'], '127.0.0.1')
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(await asyncio.wait_for(received, 1), b'')
        with socket.socket() as unopened:
            unopened.bind(('127.0.0.1', 0))
            closed_port = unopened.getsockname()[1]
        refused = await check_port('127.0.0.1', closed_port, 5)
        self.assertEqual(refused['status'], 'refused')

    async def test_dns_timeout_and_validation(self):
        with patch('app.port_check.asyncio.open_connection', side_effect=socket.gaierror()):
            self.assertEqual((await check_port('missing.example.test', 443, 1))['status'], 'dns_error')

        async def slow_connection(*args, **kwargs):
            await asyncio.sleep(10)

        with patch('app.port_check.asyncio.open_connection', side_effect=slow_connection):
            self.assertEqual((await check_port('[::1]', 443, 1))['status'], 'timed_out')
        for payload, status in (
            ({'host': 'https://localhost', 'port': 443}, 400),
            ({'host': 'localhost:443', 'port': 443}, 400),
            ({'host': 'localhost', 'port': 65536}, 422),
            ({'host': 'localhost', 'port': 443, 'timeout_seconds': 11}, 422),
        ):
            reply = await self.client.post('/api/studio/port-check', json=payload)
            self.assertEqual(reply.status_code, status, reply.text)

    async def test_remote_and_cross_origin_requests_do_not_probe(self):
        payload = {'host': '127.0.0.1', 'port': 443}
        remote = httpx.ASGITransport(app=app, client=('192.0.2.20', 52600))
        with patch('app.port_check.check_port') as probe:
            async with httpx.AsyncClient(transport=remote, base_url='http://127.0.0.1:8787') as client:
                reply = await client.post('/api/studio/port-check', json=payload)
                self.assertEqual(reply.status_code, 403)
            reply = await self.client.post('/api/studio/port-check', json=payload,
                                           headers={'Sec-Fetch-Site': 'cross-site'})
            self.assertEqual(reply.status_code, 403)
            probe.assert_not_called()
