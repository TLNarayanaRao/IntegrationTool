"""The desktop health guard's runtime side: detect stuck threads, keep the port, rotate the token."""
import asyncio
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from run_sidecar import DesktopAccess, RuntimeGuard, bind_desktop_port  # noqa: E402


def ask(app, path=RuntimeGuard.path, headers=()):
    sent = []

    async def run():
        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}

        async def send(message):
            sent.append(message)
        await app({'type': 'http', 'path': path, 'method': 'GET', 'headers': list(headers)}, receive, send)
    asyncio.run(run())
    return sent[0]['status'] if sent else None


class RuntimeGuardTest(unittest.TestCase):
    def guard(self, **options):
        calls = []

        async def inner(scope, receive, send):
            calls.append(scope['path'])
        guard = RuntimeGuard(inner, **options)
        guard.dumps = 0

        def postpone():
            guard.dumps += 1
        guard.postpone_stack_dump = postpone
        self.addCleanup(guard.worker.shutdown, False)
        return guard, calls

    def test_healthy_runtime_answers_and_other_routes_pass_through(self):
        guard, calls = self.guard()
        self.assertEqual(ask(guard), 200)
        self.assertEqual(guard.dumps, 1)
        self.assertIsNone(ask(guard, '/api/projects'))
        self.assertEqual(calls, ['/api/projects'])

    def test_threads_that_cannot_start_are_reported_without_piling_up_checks(self):
        guard, _ = self.guard(wait_seconds=0.05)
        release, started = threading.Event(), []

        def stuck():
            started.append(1)
            release.wait(10)
            return True
        guard.start_thread = stuck
        self.assertEqual([ask(guard), ask(guard), ask(guard)], [503, 503, 503])
        self.assertEqual((len(started), guard.dumps), (1, 0))
        release.set()
        guard.pending.result(5)
        self.assertEqual(ask(guard), 200)

    def test_the_check_needs_the_desktop_token(self):
        guard, _ = self.guard()
        app = DesktopAccess(guard, 'c' * 64)
        self.assertEqual(ask(app), 403)
        self.assertEqual(ask(app, headers=[(b'x-mina-desktop-token', b'c' * 64)]), 200)

    def test_binding_waits_for_the_previous_runtime_to_release_the_port(self):
        with socket.socket() as previous, socket.socket() as listener:
            previous.bind(('127.0.0.1', 0))
            port = previous.getsockname()[1]
            threading.Timer(0.6, previous.close).start()
            bind_desktop_port(listener, port, timeout=10)
            self.assertEqual(listener.getsockname()[1], port)
        with socket.socket() as busy, socket.socket() as listener:
            busy.bind(('127.0.0.1', 0))
            with self.assertRaises(OSError):
                bind_desktop_port(listener, busy.getsockname()[1], timeout=0.3)


class RestartOnTheSamePortTest(unittest.TestCase):
    def launch(self, folder, port, token):
        environment = {**os.environ, 'MINA_PORT': str(port), 'MINA_DESKTOP_TOKEN': token, 'MINA_DATA_DIR': folder,
                       'MINA_RUNTIME_LOG_DIR': os.path.join(folder, 'logs'), 'MINA_PARENT_LIFELINE': 'stdin', 'PYTHONUTF8': '1'}
        environment.pop('OPENAI_API_KEY', None)
        runtime = subprocess.Popen([sys.executable, 'run_sidecar.py'], cwd=BACKEND, env=environment, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        ports = queue.Queue()

        def read():
            for line in runtime.stdout:
                if line.startswith('MINA_DESKTOP_PORT='):
                    ports.put(int(line.split('=')[1]))

        def stop():
            if runtime.poll() is None:
                runtime.kill()
            runtime.wait(10)
            runtime.stdin.close()
            runtime.stdout.close()
        self.addCleanup(stop)
        threading.Thread(target=read, daemon=True).start()
        return runtime, ports.get(timeout=60)

    def ready(self, port, token):
        request = urllib.request.Request(f'http://127.0.0.1:{port}{RuntimeGuard.path}', headers={'X-MINA-Desktop-Token': token})
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return json.loads(response.read())['status']
            except urllib.error.HTTPError as error:
                error.close()
                return error.code
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)

    def test_a_killed_runtime_comes_back_on_its_port_with_a_new_token(self):
        folder = tempfile.TemporaryDirectory(prefix='mina-guard-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        first, port = self.launch(folder.name, 0, 'd' * 64)
        self.assertEqual(self.ready(port, 'd' * 64), 'ok')
        first.kill()
        first.wait(10)
        _, again = self.launch(folder.name, port, 'e' * 64)
        self.assertEqual(again, port)
        self.assertEqual(self.ready(port, 'e' * 64), 'ok')
        self.assertEqual(self.ready(port, 'd' * 64), 403)


if __name__ == '__main__':
    unittest.main()
