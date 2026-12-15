"""Single-endpoint TCP diagnostics for the local Studio runtime."""

import asyncio
from ipaddress import ip_address
import re
import socket
from time import perf_counter


def _tcp_host(host: str) -> str:
    name = host.strip()
    if name.startswith('[') and name.endswith(']'):
        name = name[1:-1]
        try:
            if ip_address(name).version == 6:
                return name
        except ValueError:
            pass
    else:
        try:
            return str(ip_address(name))
        except ValueError:
            pass
        try:
            hostname = name.encode('idna').decode('ascii')
            if len(hostname.rstrip('.')) <= 253 and all(
                re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
                for label in hostname.removesuffix('.').split('.')
            ):
                return hostname
        except UnicodeError:
            pass
    raise ValueError('Enter a hostname or IP address without a URL, path, or port.')


async def check_port(host: str, port: int, timeout_seconds: int) -> dict:
    target = _tcp_host(host)
    started = perf_counter()
    address = None
    try:
        async with asyncio.timeout(timeout_seconds):
            _, writer = await asyncio.open_connection(target, port, happy_eyeballs_delay=.25, interleave=1)
            try:
                address = writer.get_extra_info('peername')[0]
            finally:
                writer.close()
        status = 'reachable'
    except socket.gaierror:
        status = 'dns_error'
    except TimeoutError:
        status = 'timed_out'
    except ConnectionRefusedError:
        status = 'refused'
    except OSError:
        status = 'connection_failed'
    return {'host': host.strip(), 'port': port, 'status': status, 'address': address,
            'elapsedMs': round((perf_counter() - started) * 1000, 1)}
