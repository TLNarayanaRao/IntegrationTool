"""The exported engine answers an in-flight HTTP request before it exits on SIGTERM / Ctrl+Break."""
from __future__ import annotations

import os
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

from backend.tests.test_execution_parity_matrix import clean_environment, export_files, write_files
from backend.tests.test_final_exec_worker_shutdown import free_port, http_project, stop_signal

ENGINE_PYTHON = os.environ.get('MINA_TEST_ENGINE_PYTHON') or sys.executable


def post(port, path, answers, key):
    request = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=b'{}', method='POST',
                                     headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            answers[key] = (response.status, response.headers.get('Retry-After'))
    except urllib.error.HTTPError as error:
        answers[key] = (error.code, error.headers.get('Retry-After'))
    except Exception as error:  # noqa: BLE001 - reported by the assertions
        answers[key] = ('error', repr(error))


class EngineHttpShutdown(unittest.TestCase):
    def test_in_flight_request_is_answered_and_new_requests_get_503(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            write_files(folder, export_files(http_project()))
            port = free_port()
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
            process = subprocess.Popen([ENGINE_PYTHON, '-E', 'run.py'], cwd=folder, creationflags=flags,
                                       env=clean_environment(folder, MINA_HTTP_HOST='127.0.0.1', MINA_HTTP_PORT=str(port),
                                                             MINA_SHUTDOWN_GRACE_SECONDS='30'),
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
            collected = []
            reader = threading.Thread(target=lambda: collected.append(process.stdout.read()), daemon=True)
            reader.start()
            answers = {}
            try:
                deadline = time.monotonic() + 120
                while True:
                    if process.poll() is not None or time.monotonic() > deadline:
                        process.wait(30); reader.join(30)
                        self.fail('The engine did not listen: ' + ''.join(collected)[-3000:])
                    try:
                        socket.create_connection(('127.0.0.1', port), timeout=.5).close()
                        break
                    except OSError:
                        time.sleep(.1)
                slow = threading.Thread(target=post, args=(port, '/slow', answers, 'slow'))
                slow.start()
                time.sleep(.8)  # inside its 2 s job
                process.send_signal(stop_signal())
                time.sleep(.3)
                post(port, '/slow', answers, 'late')
                slow.join(60)
                process.wait(90)
                reader.join(30)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(30)
            output = ''.join(collected)
            self.assertEqual(answers.get('slow', (None,))[0], 200, str(answers) + output[-3000:])
            self.assertEqual(answers.get('late'), (503, '5'), str(answers) + output[-3000:])
            self.assertEqual(process.returncode, 0, output[-3000:])
            self.assertIn('Shutdown complete', output)


if __name__ == '__main__':
    unittest.main()
