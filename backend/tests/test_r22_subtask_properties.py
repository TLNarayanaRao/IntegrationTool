"""Optional name/value properties that a Call Sub Task sends beside the Sub Task input."""
import asyncio
import json
import unittest

from app.debugger import DebugManager
from app.execution_history import replay_input
from app.mapping_literals import call_properties, mapped_boundary
from app.models import DebugRequest, Project, RunRequest, SubtaskRunRequest
from app.runtime import WorkflowRuntime


def step(name, kind, x, **config):
    return {'id': name, 'name': name, 'type': kind, 'position': {'x': x, 'y': 0}, 'config': config}


def task(name, kind, steps):
    return {'id': name, 'name': name, 'kind': kind, 'activities': steps, 'transitions': [
        {'id': f'{a["id"]}-{b["id"]}', 'source': a['id'], 'target': b['id']} for a, b in zip(steps, steps[1:])]}


READ = {'inputMappings': {'order': '${context.properties.orderId}', 'all': '${context.properties}', 'payload': '${input}'}}


def project(call, *more, child=None):
    return Project.model_validate({'id': 'p', 'name': 'P', 'active_task_id': 'Main', 'tasks': [
        task('Main', 'starter', [step('Tick', 'timer', 0, operation='schedule', scheduleMode='dateTime'),
                                 step('Call', 'call_task', 1, taskId='Child', inputMappings=call), step('Done', 'end', 2)]),
        task('Child', 'subtask', child or [step('Start', 'start', 0), step('End', 'end', 1, **READ)]), *more]})


def run(item, name='Main', value=None, **options):
    target = next(entry for entry in item.tasks if entry.id == name)
    result = asyncio.run(WorkflowRuntime().run(target, value or {'n': 7}, {}, {'orderId': 'environment'}, project=item, **options))
    return result


def returned(item, **options):
    result = run(item, **options)
    assert result.status == 'completed', result.logs
    return result.activity_outputs['Call']['output'] if 'output' in result.activity_outputs['Call'] else result.activity_outputs['Call']


ORDER = {'$properties.0': '{}', '$properties.0.name': 'orderId', '$properties.0.value': '${input.n}'}


class CallPropertyTests(unittest.TestCase):
    def test_nothing_mapped_changes_nothing(self):
        values, rules = {'a': 1}, {'a': '1'}
        self.assertEqual(call_properties(values, rules), ({}, values, rules, []))
        self.assertEqual(call_properties({}, None), ({}, {}, {}, []))

    def test_forms_of_properties(self):
        rows = {'0': {'name': 'a', 'value': 1}, '10': {'name': 'c', 'value': 3}, '2': {'name': 'b', 'value': None}}
        for raw, expected in (
                (rows, {'a': 1, 'b': None, 'c': 3}),
                ([{'name': 'a', 'value': [1]}], {'a': [1]}),
                ({'name': 'a', 'value': 1}, {'a': 1}),
                ({'orderId': 5, 'region': 'EU'}, {'orderId': 5, 'region': 'EU'}),
                ('{"orderId": 5}', {'orderId': 5}),
                (None, {}), ('', {}), ({}, {}), ([], {})):
            with self.subTest(raw=raw):
                self.assertEqual(call_properties({'$properties': raw}, {'$properties': 'x'})[0], expected)
        self.assertEqual(list(call_properties({'$properties': rows}, {'$properties': 'x'})[0]), ['a', 'b', 'c'])

    def test_unusable_properties_are_reported(self):
        for raw in ({'0': {'value': 1}}, [5], 'text', 7):
            with self.subTest(raw=raw):
                found, _, _, problems = call_properties({'$properties': raw}, {'$properties': 'x'})
                self.assertEqual((found, len(problems)), ({}, 1))
        self.assertEqual(call_properties({'$properties': {'0': {}}}, {'$properties.0': '{}'})[3], [])

    def test_payload_and_rules_lose_the_properties(self):
        rules = {'$properties': 'x', '$properties.0.name': 'a', 'n': '1',
                 '$occurrences': [{'target': '$properties.0.name'}, {'target': 'n'}]}
        _, payload, kept, _ = call_properties({'$properties': {'a': 1}, 'n': 1}, rules)
        self.assertEqual((payload, kept), ({'n': 1}, {'n': '1', '$occurrences': [{'target': 'n'}]}))
        self.assertEqual(mapped_boundary({}, 'payload', {'last': 1}, call_properties({}, {'$properties.0': '{}'})[2]), {'last': 1})


class RunTests(unittest.TestCase):
    def test_properties_reach_the_sub_task_beside_its_input(self):
        output = returned(project({**ORDER, 'payload': '${input}'}))
        self.assertEqual(output, {'order': 7, 'all': {'orderId': 7}, 'payload': {'n': 7}})

    def test_dynamic_name(self):
        output = returned(project({'$properties.0.name': '${input.key}', '$properties.0.value': '${input.n}', 'x': '1'}),
                          value={'key': 'customer', 'n': 3})
        self.assertEqual(output['all'], {'customer': 3})
        self.assertEqual(output['payload'], {'x': 1})

    def test_only_properties_mapped_still_passes_the_input_on(self):
        with_properties, without = returned(project(ORDER)), returned(project({}))
        self.assertEqual(with_properties['payload']['payload'], {'n': 7})
        self.assertEqual(set(with_properties['payload']), set(without['payload']))
        self.assertEqual(without['all'], {})
        self.assertIsNone(without.get('order'))

    def test_properties_do_not_leak_into_the_next_call(self):
        child = [step('Start', 'start', 0), step('Inner', 'call_task', 1, taskId='Grand', inputMappings={'k': '1'}), step('End', 'end', 2)]
        grand = task('Grand', 'subtask', [step('Start', 'start', 0), step('End', 'end', 1, **READ)])
        self.assertEqual(returned(project(ORDER, grand, child=child))['all'], {})
        child[1]['config']['inputMappings'] = {'k': '1', '$properties': '${context.properties}'}
        self.assertEqual(returned(project(ORDER, grand, child=child))['all'], {'orderId': 7})

    def test_the_caller_has_no_properties_of_its_own(self):
        item = project(ORDER)
        item.tasks[0].activities[2].config = {'inputMappings': {'p': '${context.properties.orderId}'}}
        self.assertIsNone(run(item).output.get('p'))

    def test_name_missing_is_a_warning(self):
        result = run(project({'$properties.0.value': '5', 'x': '1'}))
        self.assertEqual(result.status, 'completed')
        self.assertTrue(any(entry['level'] == 'WARN' and 'without a name' in entry['message'] for entry in result.logs))

    def test_parallel_branches_and_dotted_names(self):
        child = task('Child', 'subtask', [step('Start', 'start', 0), step('A', 'log', 1, message='a'), step('B', 'log', 1, message='b'),
                                          step('End', 'end', 2, inputMappings={'v': '${context.properties.order.id}'})])
        child['transitions'] = [{'id': f'{a}{b}', 'source': a, 'target': b} for a, b in (('Start', 'A'), ('Start', 'B'), ('A', 'End'), ('B', 'End'))]
        item = project({'$properties.0.name': 'order.id', '$properties.0.value': '9'})
        item.tasks[1] = type(item.tasks[1]).model_validate(child)
        self.assertEqual(returned(item), {'v': 9})

    def test_direct_run_of_a_sub_task(self):
        result = run(project({}), 'Child', task_properties={'orderId': 'A-1'})
        self.assertEqual(result.output['order'], 'A-1')

    def test_an_old_start_mapping_still_works(self):
        child = [step('Start', 'start', 0, inputMappings={'payload': '${input.n}'}), step('End', 'end', 1, inputMappings={'v': '${last}'})]
        self.assertEqual(returned(project({'n': '4'}, child=child)), {'v': 4})


class ExportTests(unittest.TestCase):
    def test_the_exported_engine_sends_the_same_properties(self):
        import subprocess
        import sys
        import tempfile
        from backend.tests.test_cp_engine_hooks import archive, clean_environment
        parent = task('Parent', 'subtask', [step('Start', 'start', 0), step('Call', 'call_task', 1, taskId='Child',
                                                                             inputMappings={**ORDER, 'payload': '${input}'}), step('End', 'end', 2)])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            package = archive(folder, project({}, parent))
            done = subprocess.run([sys.executable, str(package), '--environment', 'local', '--task', 'Parent', '--input', '{"n": 7}'], cwd=folder,
                                  capture_output=True, text=True, encoding='utf-8', timeout=90, env=clean_environment())
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn('"orderId":7', done.stdout.replace(' ', '').replace('\n', ''))


class DebugTests(unittest.TestCase):
    def session(self, item, task_id, **options):
        async def scenario():
            debugger = DebugManager(WorkflowRuntime())
            view = debugger.start(item, task_id, {'n': 7}, {}, {}, [], test_mode=True, **options)
            for _ in range(8):
                if view['status'] in ('completed', 'failed'):
                    break
                view = await debugger.action(view['sessionId'], 'step_into')
            return debugger.sessions[view['sessionId']], view
        return asyncio.run(scenario())

    def test_step_into_gives_the_same_properties_as_run(self):
        state, view = self.session(project({**ORDER, 'payload': '${input}'}), 'Main')
        self.assertEqual(view['status'], 'completed', view['logs'][-3:])
        self.assertIn('"orderId": 7', json.dumps(view, default=str))

    def test_debug_a_sub_task_directly(self):
        _, view = self.session(project({}), 'Child', task_properties={'orderId': 'A-2'})
        self.assertEqual(view['status'], 'completed', view['logs'][-3:])
        self.assertIn('A-2', json.dumps(view, default=str))


class RequestTests(unittest.TestCase):
    def test_requests_accept_properties(self):
        for model, extra in ((RunRequest, {}), (DebugRequest, {}), (SubtaskRunRequest, {'test_subtask': True})):
            self.assertEqual(model.model_validate({**extra}).task_properties, {})
            self.assertEqual(model.model_validate({**extra, 'task_properties': {'a': 1}}).task_properties, {'a': 1})
            with self.assertRaises(ValueError):
                model.model_validate({**extra, 'task_properties': [1]})

    def test_replay_keeps_properties_only_with_consent(self):
        self.assertEqual(replay_input({}, enabled=False, taskProperties={}), {'input': {}})
        self.assertIsNone(replay_input({}, enabled=False, taskProperties={'a': 1}))
        self.assertEqual(replay_input({}, enabled=True, taskProperties={'a': 1}), {'input': {}, 'taskProperties': {'a': 1}})


if __name__ == '__main__':
    unittest.main()
