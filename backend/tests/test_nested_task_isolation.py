"""Repeated local activity IDs in independent call chains must not leak outputs."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from app.debugger import DebugManager
from app.models import Project
from app.raw_python import engine_python_files
from app.runtime import WorkflowRuntime


def build_project():
    tasks = []
    for route in range(4):
        for depth in range(9):
            uid = f'r{route}d{depth}'
            child = f'r{route}d{depth + 1}'
            nodes = []
            links = []

            def add(key, kind, **config):
                if nodes:
                    links.append(dict(id=f'{uid}-{key}', source=nodes[-1]['id'], target=key))
                nodes.append(dict(id=key, name=key, type=kind, config=config))

            add('Start', 'start')
            marker = '${input.marker}'
            if depth in (2, 6):
                algorithm = 'GZIP' if depth == 2 else 'Zlib'
                add('Compress', 'basic', operation='compress_payload', payloadCompression=algorithm,
                    inputMappings={'payload': marker})
                add('Restore', 'basic', operation='decompress_payload', payloadCompression=algorithm,
                    payloadResultFormat='Text', inputMappings={'payload': '${Compress.binaryContent}'})
                marker = '${Restore.text}'
            add('Compose', 'mapper', mappings=[
                dict(target='marker', source=marker),
                dict(target='include', source='${input.include}'),
                dict(target='rows', source='${input.rows}')])
            if depth == 8:
                links[0].update(type='success_condition', condition='${input.include} = true')
                add('End', 'end', inputMappings={
                    'result.id': '${input.marker}', 'result.selected': '${activities.Compose.output.marker}',
                    'result.rows': '${input.rows}'})
                links.append(dict(id='skip', source='Start', target='End', type='success_no_match'))
            else:
                if depth == 4:
                    add('Wait', 'basic', operation='sleep', duration=1, unit='milliseconds')
                add('Call', 'call_task', taskId=child, inputMappings={'payload': '${activities.Compose.output}'})
                add('End', 'end', inputMappings={'result.id': '${last.id}',
                    'result.rows': '${last.rows}', 'result.selected': '${last.selected}'})
            tasks.append(dict(id=uid, name=uid, kind='starter' if depth == 0 else 'subtask',
                              activities=nodes, transitions=links, groups=[]))
    return dict(id='chains', name='Chains', tasks=tasks, resources=[])


class NestedIsolation(unittest.IsolatedAsyncioTestCase):
    def test_skipped_parent_does_not_pick_up_same_id_child_output(self):
        model = Project.model_validate(build_project())
        parent, child = model.tasks[:2]
        ctx = dict(_process=parent, context={'taskId': parent.id}, activities={}, tasks={})
        WorkflowRuntime.begin_task_outputs(parent, {}, ctx['activities'], ctx['tasks'])
        fork, baseline = WorkflowRuntime.fork_call_outputs(ctx)
        record = WorkflowRuntime.begin_task_outputs(child, {}, fork['activities'], fork['tasks'])
        for key in ('Compose', 'Unique'):
            record['activities'][key] = fork['activities'][key] = {'output': key}
        WorkflowRuntime.publish_call_outputs(ctx, fork, baseline)
        self.assertNotIn('Compose', ctx['activities'])
        self.assertEqual(ctx['activities']['Unique']['output'], 'Unique')
        self.assertEqual(ctx['tasks'][child.id]['activities']['Compose']['output'], 'Compose')

    async def test_four_starters_and_32_subtasks_with_shared_local_ids(self):
        project = build_project()
        model = Project.model_validate(project)
        runtime = WorkflowRuntime()
        manager = DebugManager(runtime)
        cases = []
        for i in range(16):
            marker = f'order-{i}-☃'
            include = i % 8 < 4
            rows = [{'marker': marker, 'qty': 0, 'flag': False}, {'nested': [marker]}]
            cases.append((f'r{i % 4}d0', dict(marker=marker, include=include, rows=rows),
                          dict(id=marker, selected=marker if include else None, rows=json.loads(json.dumps(rows)))))

        async def check(task_id, payload, expected):
            task = next(t for t in model.tasks if t.id == task_id)
            result = await runtime.run(task, payload, project=model)
            self.assertEqual(result.status, 'completed', result.logs[-1:])
            self.assertEqual(result.output, expected)
            self.assertEqual(len(result.task_outputs), 9)
            sid = manager.start(model, task_id, payload, {}, {}, [], pause_on_error=False)['sessionId']
            view = await manager.action(sid, 'continue')
            self.assertEqual(view['status'], 'completed', view['logs'][-1:])
            self.assertEqual(view['output'], expected)
            self.assertEqual(len(view['taskOutputs']), 9)

        await asyncio.gather(*(check(*case) for case in cases))
        self.assertFalse(runtime._active_execution)
        self.assertFalse(runtime._active_activity)
        self.assertLessEqual(len(manager.sessions), manager.history_limit)

        script = """
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
from application.main import run_task, RUNTIME
async def check(task_id, payload, expected):
    actual = await run_task(task_id, payload)
    assert actual == expected, (actual, expected)
async def main():
    await asyncio.gather(*(check(*case) for case in json.load(sys.stdin)))
    assert not RUNTIME._active_execution and not RUNTIME._active_activity
asyncio.run(main())
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'nested.pympkg'
            files = await asyncio.to_thread(engine_python_files, project, {'local': []})
            with ZipFile(path, 'w') as archive:
                for name, content in files.items():
                    archive.writestr(name, content)
            result = await asyncio.to_thread(subprocess.run, [sys.executable, '-I', '-c', script, str(path)],
                                             cwd=folder, input=json.dumps(cases), capture_output=True,
                                             text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)