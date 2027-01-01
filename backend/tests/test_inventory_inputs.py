"""Every palette activity with missing or wrong settings: a job fails with a message for people, or works.

A raw Python error such as "'list' object has no attribute 'get'" tells a user nothing about the setting to correct.
"""
import asyncio
import json
import re
import tempfile
import time
import unittest
from pathlib import Path

from app.runtime import WorkflowRuntime
from tests import inventory_cases as cases
from tests.test_execution_parity_matrix import act, chain, isolated, task
from tests.test_inventory_core import core_flows, messaging_flows
from tests.test_r12_export_activity_coverage import palette_activities

RAW = re.compile(r'object has no attribute|NoneType|not subscriptable|KeyError|unexpected keyword|argument must be|must be str|unsupported operand|object is not|(list|string) indices'
                 r'|values to unpack|cannot unpack|invalid literal|could not convert|missing \d+ required|expected str|referenced before|is not iterable|^Expecting value|index out of range')
CODE = {'command', 'sourceCode'}  # would run a program
CONNECTIONS = {item.type: item.id for item in cases.RESOURCES}


def settings():
    """The settings that the inventory flows use for each operation: names that the engine really reads."""
    names = {}
    for flow in [*core_flows(), *messaging_flows()]:
        for step in flow.task().activities:
            key = step.type, str(step.config.get('operation') or '')
            names.setdefault(key, set()).update(name for name in {**step.config, **(step.config.get('inputMappings') or {})}
                                                if name not in ('operation', 'resourceId', 'taskId', 'inputMappings'))
    return names


def variants(kind, operation, names):
    base = {'operation': operation} if operation else {}
    connection = {'resourceId': CONNECTIONS[kind]} if kind in CONNECTIONS else {}
    quick = {'timeout': .2, 'receiveTimeout': 200 if kind in ('ems', 'jms') else .2, 'timeoutSeconds': 1, 'requestTimeout': 200}
    safe = names - CODE
    yield 'nothing', {**base, **quick}, {'a': 1}
    yield 'connection only', {**base, **connection, **quick}, {}
    yield 'blank', {**base, **dict.fromkeys(names, ''), **connection, **quick}, {'v': 'text'}
    yield 'null', {**base, **dict.fromkeys(names), **connection, **quick}, {'v': [1, 2]}
    yield 'word', {**base, **dict.fromkeys(safe, 'abc'), **connection, **quick}, {}
    yield 'list', {**base, **dict.fromkeys(safe, [1, 'x']), **connection, **quick}, {'v': 5}


class InventoryInputs(unittest.TestCase):
    def test_wrong_settings_give_a_message_for_people(self):
        names, found, late = settings(), {}, []

        async def sweep():
            runtime, free, jobs = WorkflowRuntime(), asyncio.Semaphore(16), []

            async def one(kind, operation, name, config, payload):
                flow = task('f', [act('start', 'start'), act('x', kind, **config), act('end', 'end')], chain('start', 'x', 'end'))
                project = cases.project([], flow)
                async with free:
                    started = time.perf_counter()
                    result = await asyncio.wait_for(runtime.run(flow, payload, {item.id: item for item in project.resources}, properties=dict(cases.PROPERTIES),
                                                                project=project, environment='local'), 60)
                messages = [re.sub(r'^Activity failed: .*? in [\d.]+ ms: ', '', entry['message']) for entry in result.logs if entry['message'].startswith('Activity failed')]
                if any(not text.strip() or RAW.search(text) for text in messages):
                    found[f'{kind}.{operation} {name}'] = messages
                if time.perf_counter() - started > 35:  # a request or receive without a time limit waits 30 seconds
                    late.append(f'{kind}.{operation} {name}')
            for kind, operation in sorted(palette_activities()):
                if kind in ('start', 'end', 'catch') or operation == 'sleep':
                    continue
                for name, config, payload in variants(kind, operation, names.get((kind, operation), set())):
                    jobs.append(one(kind, operation, name, config, payload))
            await asyncio.gather(*jobs)
            await asyncio.to_thread(runtime.close_publishers)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root, isolated(Path(root)):
            asyncio.run(sweep())
        self.assertEqual(found, {}, json.dumps(found, indent=1, ensure_ascii=False))
        self.assertEqual(late, [])

    def test_unreadable_json_names_its_setting(self):
        from app.event_contracts import execute as event
        from app.trading_partner import execute as partner
        with self.assertRaisesRegex(ValueError, 'CloudEvent is not JSON'):
            event('cloudevent_decode', {}, 'abc')
        with self.assertRaisesRegex(ValueError, 'transaction rules must be JSON'):
            partner('edi_render', {'transactionRules': 'abc'}, {}, '', None)


if __name__ == '__main__':
    unittest.main()
