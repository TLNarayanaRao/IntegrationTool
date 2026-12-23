"""AI Build must answer when the runtime is started like the installed Studio starts it.

The desktop shell keeps a pipe open on the runtime's standard input and the
runtime blocks reading it to notice that Studio quit. On Windows that pending
read also blocked the first load of native libraries. Attaching a mapping
workbook loads numpy, so listing XSD roots and generating a design never
returned, while the browser setup worked."""
import base64
import io
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
TOKEN = 'b' * 64
XSD = b'''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
<xs:element name="Order"><xs:complexType><xs:sequence><xs:element name="orderId" type="xs:string"/></xs:sequence></xs:complexType></xs:element>
<xs:element name="OrderBatch" type="xs:string"/></xs:schema>'''


def workbook():
    from openpyxl import Workbook
    book, content = Workbook(), io.BytesIO()
    book.active.title = 'Mapping'
    book.active.append(['Source', 'Target'])
    book.active.append(['orderId', 'orderId'])
    book.save(content)
    return content.getvalue()


class DesktopLifelineTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='mina-lifeline-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        environment = {**os.environ, 'MINA_PORT': '0', 'MINA_DESKTOP_TOKEN': TOKEN, 'MINA_DATA_DIR': folder.name,
                       'MINA_RUNTIME_LOG_DIR': os.path.join(folder.name, 'logs'), 'MINA_PARENT_LIFELINE': 'stdin', 'PYTHONUTF8': '1'}
        environment.pop('OPENAI_API_KEY', None)
        self.runtime = subprocess.Popen([sys.executable, 'run_sidecar.py'], cwd=BACKEND, env=environment, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(self._stop)
        ports = queue.Queue()

        def read():
            for line in self.runtime.stdout:
                if line.startswith('MINA_DESKTOP_PORT='):
                    ports.put(int(line.split('=')[1]))
        threading.Thread(target=read, daemon=True).start()
        self.base = f'http://127.0.0.1:{ports.get(timeout=60)}'
        deadline = time.monotonic() + 60
        while True:
            try:
                self._request('/api/health', timeout=2)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)

    def _stop(self):
        if self.runtime.poll() is None:
            self.runtime.kill()
        self.runtime.wait(10)
        self.runtime.stdin.close()
        self.runtime.stdout.close()

    def _request(self, path, body=None, timeout=30):
        request = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={'Content-Type': 'application/json', 'X-MINA-Desktop-Token': TOKEN})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())

    def test_ai_build_answers_and_closing_the_lifeline_still_stops_the_runtime(self):
        assets = [{'name': 'order.xsd', 'content': base64.b64encode(XSD).decode()},
                  {'name': 'mapping.xlsx', 'content': base64.b64encode(workbook()).decode()}]
        inspected = self._request('/api/ai/design-assets/inspect', {'design_assets': assets})
        self.assertEqual(inspected['mapping.xlsx']['worksheets'], ['Mapping'])
        roots = inspected['order.xsd']['roots']
        self.assertEqual([root['label'] for root in roots], ['Order', 'OrderBatch'])
        design = self._request('/api/ai/generate', {
            'requirement': 'Receive orders from Kafka and send them to a REST API.', 'scope': 'project'})
        self.assertTrue(design['project']['tasks'])
        self.runtime.stdin.close()  # Studio quit
        self.runtime.wait(20)


if __name__ == '__main__':
    unittest.main()
