"""Verify that the exact PyInstaller output boots like the desktop app starts it and that AI Build answers."""
from __future__ import annotations

import base64
import io
import json
import os
from collections import deque
from queue import Empty, Queue
import re
from secrets import token_hex
import subprocess
import sys
import tempfile
from threading import Thread
import time
import urllib.error
import urllib.request
from pathlib import Path


def verify_designer(base_url: str) -> int:
    """Fetch the packaged designer, not just a healthy backend with missing assets."""
    with urllib.request.urlopen(base_url+'/',timeout=5) as response:
        html=response.read().decode('utf-8')
    assets=set(re.findall(r'(?:src|href)="(/assets/[^"<>]+)"',html))
    if not assets:raise RuntimeError('Packaged designer has no generated asset references')
    for asset in assets:
        with urllib.request.urlopen(base_url+asset,timeout=10) as response:
            content_type=response.headers.get_content_type()
            if not response.read():raise RuntimeError('Empty designer asset: '+asset)
        if asset.endswith('.js') and content_type not in ('text/javascript','application/javascript'):
            raise RuntimeError('Designer JavaScript is missing or served with the wrong content type: '+asset)
        if asset.endswith('.css') and content_type!='text/css':
            raise RuntimeError('Designer CSS is missing or served with the wrong content type: '+asset)
    return len(assets)


SMOKE_XSD = b"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="Order"><xs:complexType>
<xs:sequence><xs:element name="orderId" type="xs:string"/></xs:sequence></xs:complexType></xs:element></xs:schema>"""


def verify_ai_build(base_url: str, token: str, timeout: float = 45) -> None:
    """Reading a workbook loads native libraries on first use, which hung while the parent lifeline was being read."""
    from openpyxl import Workbook
    book, workbook = Workbook(), io.BytesIO()
    book.active.title = 'Mapping'
    book.active.append(['Source', 'Target'])
    book.active.append(['orderId', 'orderId'])
    book.save(workbook)

    def post(route, body):
        request = urllib.request.Request(base_url + route, data=json.dumps(body).encode(), headers={
            'Content-Type': 'application/json', 'X-MINA-Desktop-Token': token})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    inspected = post('/api/ai/design-assets/inspect', {'design_assets': [
        {'name': 'order.xsd', 'content': base64.b64encode(SMOKE_XSD).decode('ascii')},
        {'name': 'mapping.xlsx', 'content': base64.b64encode(workbook.getvalue()).decode('ascii')}]})
    if inspected['mapping.xlsx'].get('worksheets') != ['Mapping']:
        raise RuntimeError(f'Packaged AI Build did not read the mapping workbook: {inspected}')
    if [root['label'] for root in inspected['order.xsd'].get('roots', [])] != ['Order']:
        raise RuntimeError(f'Packaged AI Build did not list the XSD root: {inspected}')
    design = post('/api/ai/generate', {'requirement': 'Receive orders from Kafka and send them to a REST API.', 'scope': 'project'})
    if not design.get('project', {}).get('tasks'):
        raise RuntimeError('Packaged AI Build did not generate a design')


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: smoke-test-packaged-runtime.py <runtime-executable>", file=sys.stderr)
        return 2
    executable = Path(sys.argv[1]).resolve()
    if not executable.is_file():
        print(f"Runtime executable does not exist: {executable}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="mina-smoke-") as data_dir:
        environment = os.environ.copy()
        token = token_hex(32)
        environment.update(MINA_PORT="0", MINA_DESKTOP_TOKEN=token, MINA_DATA_DIR=data_dir, MINA_LOG_LEVEL="warning", PYTHONUTF8="1", MINA_PARENT_LIFELINE="stdin")
        environment.pop("OPENAI_API_KEY", None)  # The check must not call a model provider.
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen([str(executable)], cwd=executable.parent, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=flags)
        recent = deque(maxlen=60)
        announcements = Queue()

        def read_stdout():
            for line in process.stdout:
                recent.append(line)
                match = re.fullmatch(r'MINA_DESKTOP_PORT=(\d+)\s*', line)
                if match:
                    announcements.put(int(match.group(1)))
            announcements.put(None)

        reader = Thread(target=read_stdout, daemon=True)
        reader.start()
        try:
            deadline = time.monotonic() + 60
            try:
                port = announcements.get(timeout=60)
            except Empty:
                port = None
            if port is None:
                print('Packaged runtime did not announce a port.\n' + ''.join(recent), file=sys.stderr)
                return 1
            health = urllib.request.Request(f'http://127.0.0.1:{port}/api/health', headers={'X-MINA-Desktop-Token': token})
            last_error = ""
            while time.monotonic() < deadline:
                exit_code = process.poll()
                if exit_code is not None:
                    output = ''.join(recent)
                    print(f"Packaged runtime exited with code {exit_code}:\n{output}", file=sys.stderr)
                    return 1
                try:
                    with urllib.request.urlopen(health, timeout=1) as response:
                        payload = json.loads(response.read())
                    if response.status == 200 and payload.get("status") == "ok":
                        try:
                            with urllib.request.urlopen(health.full_url, timeout=2):
                                raise RuntimeError('Packaged runtime admitted an anonymous API request')
                        except urllib.error.HTTPError as denied:
                            if denied.code != 403:
                                raise
                        asset_count=verify_designer(f'http://127.0.0.1:{port}')
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/legal/THIRD_PARTY_NOTICES.txt", timeout=5) as legal:
                            if b'THIRD-PARTY NOTICES' not in legal.read():raise RuntimeError('Renderer license notices are not served')
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/legal/SBOM.cdx.json", timeout=5) as legal:
                            if json.loads(legal.read()).get('bomFormat')!='CycloneDX':raise RuntimeError('Renderer SBOM is not served')
                        try:
                            verify_ai_build(f'http://127.0.0.1:{port}', token)
                        except Exception as exc:
                            print(f'Packaged AI Build check failed: {exc}\n' + ''.join(recent), file=sys.stderr)
                            return 1
                        # Closing standard input is how Studio stops the runtime.
                        process.stdin.close()
                        try:
                            process.wait(timeout=20)
                        except subprocess.TimeoutExpired:
                            print('Packaged runtime kept running after Studio closed its lifeline', file=sys.stderr)
                            return 1
                        print(f"Packaged runtime health, AI Build, shutdown, designer ({asset_count} assets) and legal routes passed on port {port}")
                        return 0
                except Exception as exc:
                    last_error = str(exc)
                time.sleep(0.25)
            print(f"Packaged runtime did not become healthy: {last_error}\n{''.join(recent)}", file=sys.stderr)
            return 1
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=5)
            reader.join(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
