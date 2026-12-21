"""Helpers for resource-release (leak) regression tests.

Used by the test_r16_* modules: thread snapshots, waiting for owned threads to
end, a free-port check and a fake child process whose stop behaviour can be
chosen (exits on terminate, ignores terminate, ignores everything).
"""
from __future__ import annotations

import socket
import subprocess
import threading
import time


def thread_names(prefix: str = '') -> list[str]:
    return sorted(thread.name for thread in threading.enumerate() if thread.name.startswith(prefix))


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def new_threads(before: set[threading.Thread], prefix: str = 'mina-', timeout: float = 5.0) -> list[str]:
    """Threads started since ``before`` (matching ``prefix``) still alive after ``timeout``."""
    def leftovers():
        return [thread for thread in threading.enumerate()
                if thread not in before and thread.name.startswith(prefix) and thread.is_alive()]
    wait_until(lambda: not leftovers(), timeout)
    return sorted(thread.name for thread in leftovers())


def port_is_free(port: int, host: str = '127.0.0.1') -> bool:
    probe = socket.socket()
    try:
        probe.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class FakeProcess:
    """A child process double. ``ignores``: 'nothing', 'terminate' or 'everything'."""
    _next_pid = 90000

    def __init__(self, ignores: str = 'nothing'):
        FakeProcess._next_pid += 1
        self.pid = FakeProcess._next_pid
        self.ignores = ignores
        self.returncode = None
        self.calls: list[str] = []
        self.stdin = self.stdout = self.stderr = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.calls.append('terminate')
        if self.ignores == 'nothing':
            self.returncode = -15

    def kill(self):
        self.calls.append('kill')
        if self.ignores != 'everything':
            self.returncode = -9

    def wait(self, timeout=None):
        self.calls.append('wait')
        if self.returncode is None:
            raise subprocess.TimeoutExpired('fake-java', timeout)
        return self.returncode

    @property
    def alive(self) -> bool:
        return self.returncode is None
