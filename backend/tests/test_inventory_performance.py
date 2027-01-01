"""A time budget for every activity flow, and no growth of threads or memory over many jobs.

The limits are generous on purpose: they find an activity that became many times slower, not a busy computer.
"""
import asyncio
import gc
import statistics
import tempfile
import threading
import time
import unittest
from pathlib import Path

import psutil

from app.runtime import WorkflowRuntime
from app.sap import SapAdapter
from tests import inventory_cases as cases
from tests.test_execution_parity_matrix import isolated
from tests.test_inventory_core import core_flows, messaging_flows

STARTS_A_PROCESS = {'java': 30, 'variables': 5}   # seconds for one job; a compiler or a shell starts
BUDGET = 1.0
SINGLE_USE = {'message_state', 'stores'}          # durable state: the second job correctly answers differently


class Performance(unittest.TestCase):
    maxDiff = None

    def test_every_flow_stays_within_its_budget(self):
        flows = [flow for flow in [*core_flows(), *messaging_flows()] if flow.kind == 'starter']
        slow, failed = {}, {}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root, isolated(Path(root)):
            (Path(root) / 'in').mkdir()
            (Path(root) / 'in/in.txt').write_text('x', encoding='utf-8')
            project = cases.project(flows)
            tasks = {task.id: task for task in project.tasks}

            async def work():
                runtime = WorkflowRuntime()
                for flow in flows:
                    rounds = 1 if flow.name in SINGLE_USE or flow.name.startswith('on_') or flow.name in STARTS_A_PROCESS else 4
                    times = []
                    for _ in range(rounds):
                        started = time.perf_counter()
                        result = await asyncio.wait_for(runtime.run(tasks[flow.name], flow.payload, {item.id: item for item in project.resources}, properties=dict(cases.PROPERTIES), project=project, environment='local'), 120)
                        times.append(time.perf_counter() - started)
                        if result.status != ('failed' if flow.fails else 'completed'):
                            failed[flow.name] = [entry['message'] for entry in result.logs if entry.get('level') == 'ERROR'][:1]
                            break
                    if statistics.median(times) > STARTS_A_PROCESS.get(flow.name, BUDGET * max(1, len(flow.steps) / 4)):
                        slow[flow.name] = round(statistics.median(times), 2)
                await runtime.drain_background()
                await asyncio.to_thread(runtime.close_publishers)
            asyncio.run(work())
        self.assertEqual((failed, slow), ({}, {}))

    def test_many_jobs_leave_nothing_behind(self):
        names = ('records', 'patterns', 'kafka', 'jms_send_receive', 'sap_to_brokers')
        flows = [flow for flow in [*core_flows(), *messaging_flows()] if flow.name in names]
        self.assertEqual(len(flows), len(names))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root, isolated(Path(root)):
            project = cases.project(flows)
            tasks = {task.id: task for task in project.tasks}

            async def work():
                runtime, readings = WorkflowRuntime(), []
                for _ in range(4):
                    for _ in range(40):
                        for flow in flows:
                            result = await runtime.run(tasks[flow.name], {}, {item.id: item for item in project.resources}, properties=dict(cases.PROPERTIES), project=project, environment='local')
                            self.assertEqual(result.status, 'completed', (flow.name, result.logs[-2:]))
                    gc.collect()
                    readings.append((threading.active_count(), psutil.Process().memory_info().rss / 2 ** 20, len(runtime.acknowledgements)))
                await asyncio.to_thread(runtime.close_publishers)
                return readings
            readings = asyncio.run(work())
        self.assertLessEqual(readings[-1][0], readings[0][0] + 4, readings)
        self.assertLess(readings[-1][1] - readings[1][1], 40, readings)  # 400 jobs after the caches have filled
        self.assertEqual(readings[-1][2], 0, readings)

    def test_idoc_parser_throughput(self):
        lines = ''.join(f'<E1EDP01 SEGMENT="1"><POSEX>{number:06}</POSEX><MENGE>3.000</MENGE><E1EDP19 SEGMENT="1"><IDTNR>BOLT</IDTNR></E1EDP19></E1EDP01>' for number in range(50))
        idoc = cases.IDOC.replace('</IDOC>', lines + '</IDOC>')
        adapter, started = SapAdapter(), time.perf_counter()
        for _ in range(300):
            result = adapter.execute('idoc_parser', {'IDoc': idoc, 'idocType': 'ORDERS05'}, None)
        seconds = time.perf_counter() - started
        self.assertEqual(len(result['SAPIDoc']['ORDERS05']['IDOC']['E1EDP01']), 50)
        self.assertLess(seconds, 15, '100,000 IDocs in ten minutes need 167 each second')


if __name__ == '__main__':
    unittest.main()
