"""Every palette activity has a working flow, and local activities answer the same in every area."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from app.debugger import DebugManager
from app.runtime import WorkflowRuntime
from tests import inventory_cases as cases
from tests.inventory_servers import descriptor_set
from tests.test_execution_parity_matrix import DEBUG_MODES, debug_path, export_path, isolated, run_path

# These need signed partner messages or a database server; the named module runs them in Run, Debug and the export.
ELSEWHERE = {
    **{('basic', f'as2_{name}'): 'test_partner_acknowledgements' for name in ('send', 'receive', 'receipt', 'mdn_receive', 'mdn_deliver', 'lookup')},
    ('basic', 'cdc_receive'): 'test_platform_extensions', ('basic', 'cdc_ack'): 'test_platform_extensions', ('jdbc', 'call'): 'test_mysql_live',
    ('basic', 'mllp_receive'): 'test_mllp_listener', ('basic', 'mllp_reply'): 'test_mllp_listener',
}


# Debug acknowledges a message when it arrives, so a job has nothing to confirm (WorkflowRuntime._settles_after_job).
RECEIPTS = {'ackId', 'ackIds', 'AckID', 'settlementToken'}


def shape(value):
    """The structure of an output: its fields and types. IDs, tokens and times differ in every run."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in value.items() if key not in RECEIPTS}
    if isinstance(value, list):
        return [shape(item) for item in value]
    return 'number' if isinstance(value, (int, float)) and not isinstance(value, bool) else type(value).__name__


def run_all(path, project, flows, folder):
    """The observed result of every flow in one area."""
    payloads = [(flow.name, flow.payload) for flow in flows]
    if path == 'export':
        return export_path(project, payloads, folder)

    async def studio():
        runtime, results = WorkflowRuntime(), []
        manager = DebugManager(runtime)
        for name, payload in payloads:
            job = run_path(runtime, project, name, payload, folder) if path == 'run' else \
                debug_path(manager, project, name, payload, folder, path.removeprefix('debug-'))
            result = await asyncio.wait_for(job, 120)
            results.append(result if path == 'run' else result[0])
        await runtime.drain_background()
        return results
    return asyncio.run(studio())


def check(test, flows, resources=()):
    """Run the flows in Run, every Debug mode and the exported application. Each must write the expected values
    and report the same outputs as Run."""
    reference = {}
    for path in ('run', *(f'debug-{mode}' for mode in DEBUG_MODES), 'export'):
        selected = [flow for flow in flows if not (flow.together and path.startswith('debug'))]
        if not selected:
            continue
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root, isolated(Path(root)):
            folder = Path(root)
            (folder / 'in').mkdir()
            (folder / 'in/in.txt').write_text('x', encoding='utf-8')
            results = run_all(path, cases.project(selected, resources=resources), selected, folder)
            for flow, result in zip(selected, results):
                with test.subTest(flow=flow.name, path=path):
                    test.assertEqual(result['status'], 'failed' if flow.fails else 'completed', result)
                    values = json.loads((folder / f'out/{flow.name}.json').read_text(encoding='utf-8'))
                    test.assertEqual({key: values.get(key) for key in flow.expect}, flow.expect)
                    seen = {**shape({'activities': result['activities'], 'output': result['output']}), 'fault': result['fault'], 'failures': result['failures']}
                    test.assertEqual(seen, reference.setdefault(flow.name, seen), f'{path} differs from Run')


def echo():
    return 'cmd /c echo hi' if os.name == 'nt' else 'echo hi'


def core_flows():
    return [*cases.file_flows(), *cases.data_flows(descriptor_set()), *cases.logic_flows(echo()), *cases.security_flows(), *cases.database_flows(), cases.java_flow()]


def messaging_flows():
    return [*cases.messaging_flows(), *cases.request_flows(), cases.publisher(), *cases.event_flows(), *cases.sap_flows(), *cases.inbound_flows()]


class Coverage(unittest.TestCase):
    def test_every_palette_activity_has_a_working_flow(self):
        from tests.inventory_servers import Servers
        from tests.test_r12_export_activity_coverage import palette_activities
        with Servers() as servers:
            flows = [*core_flows(), *messaging_flows(), *servers.flows()]
        used = {(step.type, str(step.config.get('operation') or '')) for flow in flows for step in flow.task().activities}
        kinds = {kind for kind, _ in used}
        missing = [pair for pair in palette_activities() if tuple(pair[:2]) not in used and tuple(pair[:2]) not in ELSEWHERE
                   and not (pair[0] in kinds and pair[0] in ('start', 'end', 'timer', 'mapper', 'log', 'call_task', 'catch', 'throw', 'rethrow', 'confirm', 'http_response', 'http_listener'))]
        self.assertEqual(missing, [], 'Add a flow to inventory_cases.py or inventory_servers.py for each of these activities')
        self.assertEqual(len({flow.name for flow in flows}), len(flows))
        for (_, operation), module in ELSEWHERE.items():
            self.assertIn(operation, Path(__file__).with_name(f'{module}.py').read_text(encoding='utf-8'), f'{module} no longer tests {operation}')


class CoreInventory(unittest.TestCase):
    maxDiff = None

    def test_files_and_data_formats(self):
        check(self, [*cases.file_flows(), *cases.data_flows(descriptor_set())])

    def test_logic_state_security_databases_and_code(self):
        check(self, [*cases.logic_flows(echo()), *cases.security_flows(), *cases.database_flows(), cases.java_flow()])
