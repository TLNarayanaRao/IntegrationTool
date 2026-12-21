"""Container health probe for an exported MINA Engine Python application.

The exported engine has no built-in health endpoint, so the probe checks what
the application itself exposes:

* ``MINA_CICD_HEALTH_URL`` set (``apps.<app>.health_url`` in the environment
  file): an HTTP GET to the application's own route must answer below 500.
* otherwise ``MINA_CICD_HEALTH_TCP_PORT`` set: the listener port accepts TCP.
* otherwise the application process (PID 1, ``run.py``) must be running and
  not a zombie. Event-driven applications (Kafka, JMS, file pollers, timers)
  use this mode.

Exit 0 healthy, 1 unhealthy. Standard library only; runs in well under a second.
"""
import os
import socket
import sys
import urllib.error
import urllib.request


def http_ok(url: str, timeout: float) -> bool:
    request = urllib.request.Request(url, method='GET', headers={'User-Agent': 'mina-healthcheck'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL comes from deployment config
            return response.status < 500
    except urllib.error.HTTPError as error:
        return error.code < 500
    except (urllib.error.URLError, OSError, ValueError):
        return False


def tcp_ok(port: int, timeout: float) -> bool:
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=timeout):
            return True
    except OSError:
        return False


def process_ok(pid: int = 1) -> bool:
    try:
        with open(f'/proc/{pid}/stat', encoding='ascii') as stream:
            state = stream.read().rsplit(')', 1)[1].split()[0]
        with open(f'/proc/{pid}/cmdline', 'rb') as stream:
            command = stream.read().split(b'\0')
    except (OSError, IndexError):
        return False
    return state not in ('Z', 'X') and any(part.endswith(b'run.py') for part in command)


def main() -> int:
    timeout = float(os.environ.get('MINA_CICD_HEALTH_TIMEOUT', '3'))
    url = os.environ.get('MINA_CICD_HEALTH_URL', '').strip()
    if url:
        return 0 if http_ok(url, timeout) else 1
    port = os.environ.get('MINA_CICD_HEALTH_TCP_PORT', '').strip()
    if port:
        return 0 if port.isdigit() and tcp_ok(int(port), timeout) else 1
    return 0 if process_ok() else 1


if __name__ == '__main__':
    sys.exit(main())
