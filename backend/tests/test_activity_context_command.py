"""Context, snapshot and subprocess contracts shared by Studio and Engine Python."""
import asyncio
import sys
import unittest
from unittest.mock import patch

from app.faults import MinaFault
from app.models import Activity
from app.runtime import WorkflowRuntime
from backend.tests import test_python_mapper_parity as parity


class ActivityContextCommand(unittest.TestCase):
    def test_subtask_keeps_correlation_without_payload_wrapper(self):
        check = parity.PythonMapperParityTests()
        project = check.project(input_mappings={'result': '${last}'})
        child = check.project(input_mappings={'result.id': '${last.correlationId}',
                                              'result.name': '${last.activityId}'})['tasks'][0]
        child.update(id='child', name='Child', kind='subtask')
        project['tasks'].append(child)
        for task, kind, name, config in [
            (project['tasks'][0], 'call_task', 'Call', {'taskId': 'child', 'inputMappings': {'payload': '${input.order}'}}),
            (child, 'basic', 'Context', {'operation': 'get_context'})
        ]:
            task['activities'].insert(1, dict(id=name, name=name, type=kind, config=config))
            task['transitions'] = [dict(id='a', source='Start', target=name), dict(id='b', source=name, target='End')]
        for order, expected_id in [({'qty': 1}, 'parent'), ({'correlationId': 'override'}, 'override')]:
            payload = {'order': order, 'correlation_id': 'parent'}
            expected = dict(id=expected_id, name='Context')
            check.assert_studio(project, payload, expected)
            check.assert_exports(project, payload, expected, test_zip=True)

    def test_checkpoint_nested_state_and_invalid_context(self):
        runtime = WorkflowRuntime()
        ctx = dict(last={'ids': [5]}, vars={'nested': {'value': 6}}, properties={}, input={}, logs=[], context={})
        checkpoint = Activity(id='cp', name='Save', type='basic', config={'operation': 'checkpoint'})
        asyncio.run(runtime.execute(checkpoint, ctx))
        ctx['last']['ids'].clear()
        ctx['vars']['nested']['value'] = 1
        snapshot = ctx['checkpoints'][0]['state']
        self.assertEqual(snapshot['last']['ids'], [5])
        self.assertEqual(snapshot['vars']['nested']['value'], 6)
        for value in (False, 0, [], None):
            change = Activity(id='set', name='Set', type='basic', config={'operation': 'set_context', 'values': value})
            with self.assertRaises(MinaFault):
                asyncio.run(runtime.execute(change, ctx))

    def command(self, **options):
        cfg = dict(operation='external_command', command=f'"{sys.executable}" -c "import sys;print(sys.stdin.read())"')
        cfg.update(options)
        activity = Activity(id='cmd', type='basic', name='Command', config=cfg)
        return asyncio.run(WorkflowRuntime().execute(activity, dict(input={}, last={}, context={}, properties={}, vars={})))

    def test_invalid_settings_cannot_launch_command(self):
        with patch('asyncio.create_subprocess_exec') as start:
            for settings in [{'timeoutSeconds': x} for x in ('invalid', -1, 'inf', 'NaN', 0)] + [
                {'encoding': 'missing-codec'}, {'environment': 'invalid'},
                {'outputLineSplitting': 'AtSpecifiedToken'}, {'command': '"unfinished'}
            ]:
                with self.subTest(settings=settings), self.assertRaises(MinaFault) as caught:
                    self.command(**settings)
                self.assertEqual(caught.exception.fault_type, 'InvalidInputException')
            start.assert_not_called()

    def test_timeout_reaps_the_process(self):
        launched = []
        create = asyncio.create_subprocess_exec

        async def capture(*args, **kwargs):
            process = await create(*args, **kwargs)
            launched.append(process)
            return process

        with patch('asyncio.create_subprocess_exec', side_effect=capture), self.assertRaises(MinaFault) as caught:
            self.command(command=f'"{sys.executable}" -c "import time;time.sleep(10)"', timeoutSeconds=0.1)
        self.assertEqual(caught.exception.fault_type, 'CommandExecutionError')
        self.assertIsNotNone(launched[0].returncode)

    def test_stdin_retains_zero_false_and_bytes(self):
        for value, expected in [(0, '0'), (False, 'False'), (b'abc', 'abc')]:
            self.assertEqual(self.command(input=value)['output'].strip(), expected)
