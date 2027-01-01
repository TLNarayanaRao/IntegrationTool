"""R42: loops under load, loops that fail as a whole, and Python code that changes its arguments."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import debug_details, runtime as engine
from app.debugger import DebugManager
from app.models import Project
from app.runtime import WorkflowRuntime

ROWS = [{'id': index, 'text': 'x' * 40} for index in range(400)]
DEBUG_MODES = ('continue', 'step_in', 'step_over')


def act(name, kind='log', **config):
    return {'id': name, 'name': name, 'type': kind, 'config': config, 'position': {'x': 0, 'y': 0}}


def edge(source, target, kind='success'):
    return {'id': f'{source}-{target}', 'source': source, 'target': target, 'type': kind}


def chain(*names):
    return [edge(a, b) for a, b in zip(names, names[1:])]


def group(name, kind, members, parent=None, **config):
    return {'id': name, 'name': name, 'type': kind, 'config': config, 'member_activity_ids': members, 'parent_group_id': parent}


def project(steps, edges, groups, *tasks, **fields):
    return Project.model_validate({'id': 'r42', 'name': 'R42', 'tasks': [
        {'id': 't', 'name': 'Main', 'activities': [act('start', 'start'), *steps, act('end', 'end')], 'transitions': edges, 'groups': groups, **fields}, *tasks]})


def loop(kind, count=400, *, body=None, **config):
    source = {'source': [{'id': n} for n in range(count)]} if kind.endswith('each') or kind == 'iterate' else {}
    return project([body or act('step', message='${vars.index}')], chain('start', 'step', 'end'), [group('g', kind, ['step'], **source, **config)])


async def run(flow, payload=None, runtime=None):
    return await (runtime or WorkflowRuntime()).run(flow.tasks[0], payload or {}, {}, {}, project=flow, environment='local')


async def debug(flow, payload=None, mode='continue'):
    manager = DebugManager(WorkflowRuntime())
    view = manager.start(flow, 't', payload or {}, {}, {}, [], 'local')
    while view['status'] not in ('completed', 'failed', 'stopped'):
        view = await manager.action(view['sessionId'], mode)
    return view


def messages(logs, prefix='#'):
    return [entry['message'] for entry in logs if str(entry.get('message')).startswith(prefix)]


class OtherWorkGetsItsTurn(unittest.IsolatedAsyncioTestCase):
    """A loop of quick activities never waits for anything, so it has to let other work in."""
    LOOPS = {'for_each': {}, 'iterate': {}, 'parallel_for_each': {'maxConcurrency': 8}, 'repeat': {'iterations': 400},
             'while': {'condition': '${vars.index} <= 400'}}

    async def test_requests_are_answered_while_a_loop_runs(self):
        for kind, config in self.LOOPS.items():
            with self.subTest(kind):
                turns = 0

                async def other_work():
                    nonlocal turns
                    while True:
                        turns += 1
                        await asyncio.sleep(0)
                other = asyncio.create_task(other_work())
                await asyncio.sleep(0)
                with patch.object(engine, '_LOOP_TURN_SECONDS', 0.0005):
                    result = await run(loop(kind, **config))
                other.cancel()
                self.assertEqual(result.status, 'completed')
                self.assertGreater(turns, 20)

    async def test_stop_ends_a_long_loop_and_releases_its_lock(self):
        flow = project([act('step', message='x')], chain('start', 'step', 'end'), [
            group('lock', 'critical_section', [], lockName='r42'),
            group('g', 'repeat', ['step'], 'lock', condition='${vars.index} < 0', maxIterations=10_000_000)])
        runtime = WorkflowRuntime()
        job = asyncio.create_task(run(flow, runtime=runtime))
        await asyncio.sleep(0.05)
        began = time.perf_counter()
        job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.assertLess(time.perf_counter() - began, 2)
        lock = runtime.group_locks.get('r42')  # kept only while a job uses it
        self.assertFalse(lock and lock.locked())

    async def test_a_timeout_ends_a_long_loop(self):
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(run(loop('repeat', condition='${vars.index} < 0', maxIterations=10_000_000)), 0.05)


class PayloadIsCopiedOnce(unittest.IsolatedAsyncioTestCase):
    """The same payload was copied for every pass, so the time per pass grew with the payload."""

    async def copies(self, work):
        seen, real = [], engine.snapshot_value

        def counted(value, *args):
            rows = value.get('rows') if isinstance(value, dict) else None
            held = value.get('orders') if isinstance(value, dict) else None
            seen.append(bool(rows or held))
            return real(value, *args)
        with patch.object(engine, 'snapshot_value', counted):
            result = await work
        self.assertEqual(result['status'] if isinstance(result, dict) else result.status, 'completed')
        return sum(seen)

    async def test_debug_loop(self):
        flow = loop('for_each', 100)
        self.assertLess(await self.copies(debug(flow, {'rows': ROWS})), 10)

    async def test_loop_with_retry(self):
        flow = project([act('step', message='x')], chain('start', 'step', 'end'),
                       [group('each', 'repeat', [], count=100), group('retry', 'repeat_on_error', ['step'], 'each', stopCondition='false()')])
        self.assertLess(await self.copies(run(flow, {'rows': ROWS})), 10)

    async def test_parallel_loop_with_a_list_in_a_variable(self):
        flow = project([act('keep', 'basic', operation='empty', outputName='orders'), act('step', message='x')], chain('start', 'keep', 'step', 'end'),
                       [group('g', 'parallel_for_each', ['step'], source=list(range(100)))])
        self.assertLess(await self.copies(run(flow, {'rows': ROWS})), 10)

    async def test_an_edited_payload_is_recorded_as_edited(self):
        flow = project([act('one', message='x'), act('two', message='x')], chain('start', 'one', 'two', 'end'), [])
        manager = DebugManager(WorkflowRuntime())
        view = manager.start(flow, 't', {'rows': [1]}, {}, {}, ['two'], 'local')
        view = await manager.action(view['sessionId'], 'continue')
        await manager.action(view['sessionId'], 'set_value', {'path': 'last.rows', 'value': [2]})
        view = await manager.action(view['sessionId'], 'continue')
        outputs = view['taskOutputs']['t']['activities']
        self.assertEqual((outputs['one']['output'], outputs['two']['output']), ({'rows': [1]}, {'rows': [2]}))

    def test_details_of_a_step_that_passes_its_input_on(self):
        state = {'logs': [{}], '_logSecrets': []}
        with patch.object(debug_details, 'preview', wraps=debug_details.preview) as preview:
            debug_details.attach(state, input=ROWS, output=ROWS, error=None)
        self.assertEqual(preview.call_count, 1)
        self.assertEqual(set(state['logs'][0]['details']), {'input', 'output'})


class LoopThatFailsAsAWhole(unittest.IsolatedAsyncioTestCase):
    """The fault of a loop is reported at its first activity, whose own error arrow must not run the body without the loop."""

    def flow(self, *, outside=False, catch=False, kind='parallel_for_each', **config):
        config = config or {'source': [1, 2], 'indexVariable': 'n'}
        fail = {'id': 'sub', 'name': 'Sub', 'kind': 'subtask', 'activities': [act('a', 'start'), act('b', 'throw', message='no', errorType='NO'), act('c', 'end')],
                'transitions': chain('a', 'b', 'c')}
        steps = [act('first', message='#first ${vars.n}'), act('fix', message='#fix ${vars.n}'), act('call', 'call_task', taskId='sub'), act('after', message='#after')]
        edges = chain('start', 'first', 'call', 'after', 'end')
        if outside:
            steps.append(act('handled', message='#handled ${context.error.type}'))
            edges += [edge('first', 'handled', 'error'), edge('handled', 'after')]
            members = ['first', 'call']
            steps = [step for step in steps if step['id'] != 'fix']
        else:
            edges += [edge('first', 'fix', 'error'), edge('fix', 'call')]
            members = ['first', 'fix', 'call']
        if catch:
            steps += [act('catch', 'catch'), act('caught', message='#caught ${context.error.type}'), act('done', 'end')]
            edges += chain('catch', 'caught', 'done')
        return project(steps, edges, [group('g', kind, members, **config)], fail)

    async def every_mode(self, flow):
        result = await run(flow)
        yield 'run', result.status, messages(result.logs)
        for mode in DEBUG_MODES:
            view = await debug(flow, mode=mode)
            yield mode, view['status'], messages(view['logs'])

    async def test_an_arrow_inside_the_loop_does_not_handle_it(self):
        async for mode, status, seen in self.every_mode(self.flow()):
            with self.subTest(mode):
                self.assertEqual((status, sorted(seen)), ('failed', ['#first 1', '#first 2']))

    async def test_a_loop_that_cannot_start(self):
        async for mode, status, seen in self.every_mode(self.flow(kind='for_each', source='text')):
            with self.subTest(mode):
                self.assertEqual((status, seen), ('failed', []))

    async def test_an_arrow_that_leaves_the_loop_handles_it(self):
        async for mode, status, seen in self.every_mode(self.flow(outside=True, kind='for_each', source='text')):
            with self.subTest(mode):
                self.assertEqual((status, seen), ('completed', ['#handled GROUP_VALIDATION', '#after']))

    async def test_the_catch_of_the_task_handles_it(self):
        async for mode, status, seen in self.every_mode(self.flow(catch=True)):
            with self.subTest(mode):
                self.assertEqual((status, seen[-1]), ('completed', '#caught GROUP_ROUTES_FAILED'))


class BusyProcess(unittest.IsolatedAsyncioTestCase):
    def test_helper_threads_do_not_wait_long_for_a_computing_loop(self):
        # Every file, log or database call of a thread waits for this interval several times.
        self.assertLessEqual(sys.getswitchinterval(), 0.001)

    async def test_a_loop_setting_from_an_empty_property_uses_its_default(self):
        for kind in ('for_each', 'parallel_for_each'):
            with self.subTest(kind):
                flow = loop(kind, 3, batchSize='${input.size}')
                self.assertEqual((await run(flow, {'size': ''})).status, 'completed')
                result = await run(flow, {'size': 'many'})
                self.assertEqual(result.status, 'failed')
                self.assertTrue(any("batch size must be a whole number; got 'many'" in text for text in messages(result.logs, '')))


class DeployedApplication(unittest.TestCase):
    """The worker that the Control Plane starts: a frozen event loop looked like a dead application."""

    def test_an_endless_loop_leaves_the_heartbeat_and_the_starter_controls_working(self):
        from test_final_exec_worker_shutdown import BACKEND, stop_signal, worker_environment
        timer = dict(operation='schedule', scheduleMode='dateTime', runOnceOnLocalStart=True)
        busy = {'id': 'busy', 'name': 'Busy', 'kind': 'starter', 'activities': [act('now', 'timer', **timer), act('step', message='x'), act('end', 'end')],
                'transitions': chain('now', 'step', 'end'), 'groups': [group('g', 'repeat', ['step'], condition='${vars.index} < 0', maxIterations=10 ** 9)]}
        tick = {'id': 'tick', 'name': 'Tick', 'kind': 'starter', 'transitions': chain('each', 'note', 'end'), 'activities': [
            act('each', 'timer', **timer, repeatEnabled=True, interval=1, unit='seconds'), act('note', message='#tick'), act('end', 'end')]}
        flow = Project.model_validate({'id': 'r42-worker', 'name': 'Worker', 'tasks': [busy, tick], 'active_environment': 'local', 'properties': {'local': []}})
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            folder = Path(root)
            application, beat, control, answer, output = (folder / name for name in ('application', 'beat', 'control.json', 'answer.json', 'output.txt'))
            application.mkdir()
            (application / 'project.json').write_text(json.dumps(flow.model_dump(mode='json')), encoding='utf-8')
            control.write_text(json.dumps({'revision': '1', 'enabled': ['busy', 'tick']}), encoding='utf-8')
            environment = worker_environment(folder, MINA_SHUTDOWN_GRACE_SECONDS='1', MINA_WORKER_HEARTBEAT_FILE=str(beat),
                                             MINA_STARTERS_FILE=str(control), MINA_STARTERS_STATUS_FILE=str(answer))
            with output.open('w', encoding='utf-8') as log:
                process = subprocess.Popen([sys.executable, str(BACKEND / 'run_deployment.py'), '--application', str(application), '--environment', 'local'],
                                           cwd=folder, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                           creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0)

            def wait(check, seconds, problem):
                deadline = time.monotonic() + seconds
                while not check():
                    if process.poll() is not None or time.monotonic() > deadline:
                        self.fail(f'{problem}: {output.read_text(encoding="utf-8", errors="replace")[-1500:]}')
                    time.sleep(.05)
            try:
                wait(lambda: beat.exists() and beat.read_text() == 'ready', 60, 'not ready')
                ready = beat.stat().st_mtime_ns
                wait(lambda: beat.stat().st_mtime_ns > ready, 15, 'no heartbeat while a loop runs')
                replacement = folder / 'control.new'
                replacement.write_text(json.dumps({'revision': '2', 'enabled': ['tick']}), encoding='utf-8')
                os.replace(replacement, control)
                wait(lambda: answer.exists() and json.loads(answer.read_text(encoding='utf-8')) == {'revision': '2', 'running': ['tick'], 'errors': {}},
                     15, 'the busy Starter Task did not stop')
                seen = output.read_text(encoding='utf-8', errors='replace').count('#tick')
                wait(lambda: output.read_text(encoding='utf-8', errors='replace').count('#tick') > seen, 15, 'the other Starter Task stopped too')
                process.send_signal(stop_signal())
                self.assertEqual(process.wait(20), 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


class PythonArguments(unittest.IsolatedAsyncioTestCase):
    CODE = 'def add(orders, n=0):\n    orders.append(n)\n    return len(orders)\n'

    async def test_code_that_changes_its_arguments_changes_only_its_own_copy(self):
        for parameters in ({'orders': '${input.orders}', 'n': 1}, ['${input.orders}', 1]):
            with self.subTest(type(parameters).__name__):
                flow = project([act('code', 'python', sourceCode=self.CODE, function='add', parameters=parameters), act('log', message='#${input.orders}')],
                               chain('start', 'code', 'log', 'end'), [])
                result = await run(flow, {'orders': [7]})
                self.assertEqual(result.status, 'completed', messages(result.logs, ''))
                self.assertEqual(result.activity_outputs['code']['output']['result'], 2)
                self.assertEqual(messages(result.logs), ['#[7]'])

    async def test_items_of_a_parallel_loop_do_not_see_each_others_changes(self):
        flow = project([act('keep', 'basic', operation='assign', variable='orders', value='${input.orders}'),
                        act('code', 'python', sourceCode=self.CODE, function='add', parameters={'orders': '${vars.orders}', 'n': '${vars.index}'}),
                        act('log', message='#${code.result}')], chain('start', 'keep', 'code', 'log', 'end'),
                       [group('g', 'parallel_for_each', ['code', 'log'], source=[1, 2, 3, 4])])
        result = await run(flow, {'orders': [7]})
        self.assertEqual(result.status, 'completed', messages(result.logs, ''))
        self.assertEqual(messages(result.logs), ['#2'] * 4)


if __name__ == '__main__':
    unittest.main()
