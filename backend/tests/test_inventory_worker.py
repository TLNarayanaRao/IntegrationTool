"""Every inventory flow as a starter of one deployed process: the Control Plane worker and the exported application.

All starters run side by side as on a server. Web and HL7 starters get real requests, message starters get what
another task of the same application publishes, and starters are stopped and started while the rest keeps working.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import httpx

from tests import inventory_cases as cases
from tests.inventory_servers import Servers
from tests.test_execution_parity_matrix import TIMER, export_files, start_engine, stop_signal, write_files
from tests.test_final_exec_worker_shutdown import BACKEND, worker_environment
from tests.test_inventory_core import core_flows, messaging_flows
from tests.test_mllp_listener import Sender, message
from tests.test_r36_live_starters import free_port, status_of, write

WEB = ('on_http', 'on_rest', 'on_soap', 'on_mcp')


class Deployed:
    """One running application; ``kind`` is worker or export."""

    def __init__(self, kind, project, folder):
        self.folder, self.lines = folder, []
        self.control, self.status = folder / 'a.starters', folder / 'a.starters-status'
        (folder / 'in').mkdir()
        (folder / 'in/in.txt').write_text('x', encoding='utf-8')
        self.names = [task.id for task in project.tasks if task.kind == 'starter']
        write(self.control, self.names, 'r1')
        files = {'MINA_STARTERS_FILE': str(self.control), 'MINA_STARTERS_STATUS_FILE': str(self.status)}
        if kind == 'export':
            write_files(folder, export_files(project))
            self.process = start_engine(folder, **files)
        else:
            application = folder / 'package/application'
            application.mkdir(parents=True)
            (application / 'project.json').write_text(json.dumps(project.model_dump(mode='json')), encoding='utf-8')
            self.process = subprocess.Popen([sys.executable, str(BACKEND / 'run_deployment.py'), '--application', str(application), '--environment', 'local'],
                                            cwd=folder, env=worker_environment(folder, **files), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
                                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0)
        self.readers = [threading.Thread(target=lambda stream=stream: self.lines.extend(stream), daemon=True) for stream in (self.process.stdout, self.process.stderr)]
        for reader in self.readers:
            reader.start()

    def until(self, check, seconds=60):
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.process.poll() is None:
            if value := check():
                return value
            time.sleep(.05)
        return check()

    def values(self, name):
        try:
            return json.loads((self.folder / f'out/{name}.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None

    def change(self, revision, *enabled):
        write(self.control, list(enabled), revision)
        return self.until(lambda: status_of(self.status).get('revision') == revision and status_of(self.status), 40)

    def stop(self):
        self.process.send_signal(stop_signal())
        try:
            return self.process.wait(60)
        finally:
            self.kill()

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for reader in self.readers:
            reader.join(5)
        self.process.stdout.close()
        self.process.stderr.close()


def requests(port):
    """The call of each web starter: URL path, body, and a check of the answer."""
    soap = '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><Ask>Zo\u00eb</Ask></soap:Body></soap:Envelope>'
    hello = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}}
    post = lambda path, **content: httpx.post(f'http://127.0.0.1:{port}/inventory/{path}', timeout=30, trust_env=False, **content)
    return {'on_http': lambda: post('http/17', json={'name': 'Zo\u00eb'}), 'on_rest': lambda: post('rest/17', json={'name': 'Zo\u00eb'}),
            'on_soap': lambda: post('soap', content=soap.encode(), headers={'content-type': 'text/xml; charset=utf-8'}),
            'on_mcp': lambda: post('mcp', json=hello, headers={'accept': 'application/json, text/event-stream'})}


class WorkerInventory(unittest.TestCase):
    maxDiff = None

    def test_control_plane_worker(self):
        self.deployed('worker')

    def test_exported_application(self):
        self.deployed('export')

    def deployed(self, kind):
        port, hl7 = free_port(), free_port()
        flows = [flow for flow in [*core_flows(), *messaging_flows()] if flow.name != 'timer']
        flows.append(cases.Flow('timer', [cases.step('in', 'timer', **TIMER)], {'ran': '"yes"'}, {'ran': 'yes'}))
        flows.append(cases.Flow('on_hl7', [cases.basic('in', 'mllp_receive', host='127.0.0.1', port=hl7)], {'ran': '"yes"'}, {'ran': 'yes'}))
        for flow in flows:
            if flow.name in WEB:
                flow.steps[0].config.update(host='127.0.0.1', port=port)
        with Servers() as servers, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            flows += servers.flows()
            application = Deployed(kind, cases.project(flows, resources=servers.resources), Path(root))
            self.addCleanup(application.kill)
            ready = application.until(lambda: status_of(application.status).get('revision') == 'r1' and status_of(application.status), 90)
            self.assertTrue(ready, ''.join(application.lines[-30:]))
            self.assertEqual((sorted(ready['running']), ready['errors']), (sorted(application.names), {}))

            calls = requests(port)
            for name, call in calls.items():
                with self.subTest(kind=kind, call=name):
                    answer = call()
                    self.assertEqual(answer.status_code, 201 if name == 'on_http' else 200, answer.text[:500])
            self.assertEqual(calls['on_http']().json(), {'id': 17})
            sender = Sender(hl7)
            self.addCleanup(sender.close)
            answer = sender.send(message())
            self.assertEqual((answer['MSA-1'], answer['MSA-2']), ('AA', 'M1'))

            expected = {flow.name: flow.expect for flow in flows}
            application.until(lambda: all(application.values(name) for name in expected), 90)
            for name, values in expected.items():
                with self.subTest(kind=kind, flow=name):
                    seen = application.values(name)
                    self.assertIsNotNone(seen, f'{name} did not finish: ' + ''.join(line for line in application.lines if name in line)[-1500:])
                    self.assertEqual({key: seen.get(key) for key in values}, values)

            with self.subTest(kind=kind, step='stop one starter'):
                answer = application.change('r2', *(name for name in application.names if name != 'on_http'))
                self.assertNotIn('on_http', answer['running'])
                self.assertEqual((calls['on_http']().status_code, calls['on_rest']().status_code), (503, 200))
                application.change('r3', *application.names)
                self.assertEqual(calls['on_http']().status_code, 201)
            self.assertEqual(application.stop(), 0, ''.join(application.lines[-20:]))
            self.assertEqual([line for line in application.lines if ('Traceback' in line or 'never awaited' in line) and 'no lines' not in line], [])  # the flow "faults" fails on purpose


if __name__ == '__main__':
    unittest.main()
