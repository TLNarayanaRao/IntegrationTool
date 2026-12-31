"""Optional health port for containers and load balancers: MINA_HEALTH_PORT.

GET /live answers 200 while the application's event loop responds. GET /ready
answers 200 once every starter runs and its HTTP listeners are bound, and 503
before that and while the application shuts down. GET /metrics answers the
same counts per Starter Task as Prometheus text. GET /jobs lists the jobs in
work with their current step and age; it carries Task and step names, so only a
client on the same machine or in the same container gets it.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
from typing import Any, Awaitable, Callable

LOG = logging.getLogger('mina.python')


def _same_machine(peer) -> bool:
    try:
        address = ipaddress.ip_address(str(peer[0]).split('%')[0])
        return (getattr(address, 'ipv4_mapped', None) or address).is_loopback
    except (TypeError, IndexError, ValueError):
        return False


async def with_health_port(work: Awaitable[Any], state: Callable[[], dict[str, Any]],
                           metrics: Callable[[], str] | None = None,
                           jobs: Callable[[], dict[str, Any]] | None = None) -> Any:
    value = (os.environ.get('MINA_HEALTH_PORT') or '').strip()
    if not value:
        return await work
    try:
        port = int(value)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        work.close()
        raise ValueError(f'MINA_HEALTH_PORT must be a port number between 1 and 65535, not {value}') from None
    host = (os.environ.get('MINA_HEALTH_HOST') or '127.0.0.1').strip()

    answering: set = set()

    async def answer(reader, writer):
        answering.add(asyncio.current_task())
        try:
            request = (await asyncio.wait_for(reader.readline(), 5)).decode('latin-1').split()
            while (await asyncio.wait_for(reader.readline(), 5)).strip():
                pass
            method, path = (request + ['', ''])[:2]
            path = path.split('?')[0]
            kind = 'application/json'
            if method not in ('GET', 'HEAD'):
                status, body = '405 Method Not Allowed', {'status': 'method not allowed'}
            elif path == '/live':
                status, body = '200 OK', {'status': 'live'}
            elif path == '/ready':
                body = state()
                status = '200 OK' if body['status'] == 'ready' else '503 Service Unavailable'
            elif path == '/metrics' and metrics is not None:
                status, body, kind = '200 OK', metrics(), 'text/plain; version=0.0.4; charset=utf-8'
            elif path == '/jobs' and jobs is not None:
                if _same_machine(writer.get_extra_info('peername')):
                    status, body = '200 OK', jobs()
                else:
                    status, body = '403 Forbidden', {'status': '/jobs answers only on the machine or in the container of the application'}
            else:
                status, body = '404 Not Found', {'status': 'use /live, /ready, /metrics or /jobs'}
            content = (body if isinstance(body, str) else json.dumps(body)).encode()
            writer.write(f'HTTP/1.1 {status}\r\nContent-Type: {kind}\r\nContent-Length: {len(content)}\r\n'
                         'Cache-Control: no-store\r\nConnection: close\r\n\r\n'.encode() + (b'' if method == 'HEAD' else content))
            await asyncio.wait_for(writer.drain(), 5)
        except (OSError, ValueError, asyncio.TimeoutError):
            pass  # a probe that hung up or sent something that is not HTTP
        finally:
            answering.discard(asyncio.current_task())
            writer.close()

    try:
        server = await asyncio.start_server(answer, host, port, limit=8192)
    except OSError as error:
        work.close()
        raise ValueError(f'The health port {host}:{port} cannot be opened: {error.strerror or error}') from None
    LOG.info('Health checks on http://%s:%d/live and /ready', host, port)
    try:
        return await work
    finally:
        server.close()
        if answering:  # let a probe that is being answered end before the loop closes
            await asyncio.wait(set(answering), timeout=1)
