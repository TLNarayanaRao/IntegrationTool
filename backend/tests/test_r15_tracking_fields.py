"""Tracked fields (business keys): model, evaluation, Run/Debug/engine parity and telemetry.

A Task declares ``tracked_fields`` (name + reference + optional mask). Run,
Debug and the exported Python engine evaluate them when a job ends, attach the
values to ``RunResult.tracked_fields`` and to the job's lifecycle log entry
(``trackedFields``) that deployment workers already write, and never fail a
job because a value cannot be read.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

from app import tracked_fields
from app.debugger import DebugManager
from app.models import Activity, Project, TaskDefinition, TaskVariable, TrackedField, Transition
from app.runtime import WorkflowRuntime

ROOT = Path(__file__).resolve().parents[2]


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier.title(), config=config)


def chain(*ids):
    return [Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])]


FIELDS = [
    {'name': 'orderNumber', 'expression': '${input.order.id}'},
    {'name': 'customerId', 'expression': '${activities.map.output.customer}'},
    {'name': 'card', 'expression': '${input.card}', 'mask': True},
    {'name': 'total', 'expression': '${vars.total}'},
    {'name': 'byName', 'expression': '${activities.Map.output.customer}'},
    {'name': 'shortForm', 'expression': '${map.customer}'},
    {'name': 'notRun', 'expression': '${activities.nothing.output.id}'},
    {'name': 'whole', 'expression': '${input.order}'},
]
PAYLOAD = {'order': {'id': 'SO-1001', 'lines': [1, 2]}, 'customer': 'C-77', 'card': '4111111111111111', 'amount': 12.5}


def project(fields=FIELDS, fail=False) -> Project:
    activities = [act('start', 'start'),
                  act('map', 'mapper', mappings=[{'target': 'customer', 'source': '${input.customer}', 'targetType': 'string'}]),
                  act('assign', 'basic', operation='assign', variable='total', inputMappings={'value': '${input.amount}'})]
    ids = ['start', 'map', 'assign']
    if fail:
        activities.append(act('boom', 'throw', message='rejected', errorType='REJECTED', code='R1'))
        ids.append('boom')
    activities.append(act('end', 'end'))
    ids.append('end')
    task = TaskDefinition(id='orders', name='Orders', kind='starter', activities=activities, transitions=chain(*ids),
                          task_variables=[TaskVariable(name='total', value=0)], tracked_fields=fields)
    return Project(id='tracking-project', name='Tracking', tasks=[task], active_task_id='orders')


def expected_fields():
    return [{'name': 'orderNumber', 'value': 'SO-1001'},
            {'name': 'customerId', 'value': 'C-77'},
            {'name': 'card', 'value': '…1111', 'masked': True, 'hash': hashlib.sha256(b'4111111111111111').hexdigest()},
            {'name': 'total', 'value': '12.5'},
            {'name': 'byName', 'value': 'C-77'},
            {'name': 'shortForm', 'value': 'C-77'}]


async def run(project_value):
    task = project_value.tasks[0]
    return await WorkflowRuntime().run(task, json.loads(json.dumps(PAYLOAD)), {}, {}, project=project_value, environment='local')


async def debug(project_value, step=False):
    manager = DebugManager(WorkflowRuntime())
    view = manager.start(project_value, 'orders', json.loads(json.dumps(PAYLOAD)), {}, {}, [], 'local', pause_on_error=False)
    seen_live = None
    while view['status'] not in ('completed', 'failed', 'stopped'):
        view = await manager.action(view['sessionId'], 'step_over' if step else 'continue')
        if view['status'] == 'paused' and view.get('trackedFields'):
            seen_live = view['trackedFields']
    return manager, view, seen_live


class ExpressionTests(unittest.TestCase):
    def test_references_parse_into_roots_and_segments(self):
        self.assertEqual(tracked_fields.parse_expression('${input.order.id}'), ('input', ['order', 'id']))
        self.assertEqual(tracked_fields.parse_expression("${activities.Parse.output.records[0]['order id']}"),
                         ('activities', ['Parse', 'output', 'records', 0, 'order id']))
        self.assertEqual(tracked_fields.parse_expression('input.order.id'), ('input', ['order', 'id']))
        self.assertEqual(tracked_fields.parse_expression('${IDoc-Parser.E1EDK01.BELNR}'), ('IDoc-Parser', ['E1EDK01', 'BELNR']))

    def test_invalid_references_name_the_problem(self):
        for expression, text in (('', 'Enter a reference'), ('${properties.password}', 'credentials'),
                                 ('${input..id}', 'empty path'), ('${input.id.}', 'empty path'),
                                 ('${input.a[x]}', 'brackets'), ('upper(${input.a})', 'not supported'),
                                 ('${input.a b}', 'Unexpected'),
                                 ('${input.a} and ${input.b}', 'one reference'), ('${activities}', 'Name the activity'),
                                 ('${input.' + 'a.' * 40 + 'b}', 'segments'), ('x' * 501, 'longer')):
            with self.subTest(expression=expression[:40]):
                with self.assertRaisesRegex(ValueError, text):
                    tracked_fields.parse_expression(expression)

    def test_validate_reports_names_duplicates_and_limits(self):
        self.assertEqual(tracked_fields.validate(FIELDS), [])
        problems = tracked_fields.validate([{'name': '1bad', 'expression': '${input.a}'}, {'name': 'a', 'expression': '${input.a}'},
                                            {'name': 'A', 'expression': '${input.b}'}, {'name': 'c', 'expression': '${secrets.x}'}])
        self.assertEqual(len(problems), 3, problems)
        self.assertIn('at most 20', tracked_fields.validate([{'name': f'f{i}', 'expression': '${input.a}'} for i in range(21)])[0])

    def test_evaluation_is_bounded_masked_and_never_raises(self):
        ctx = {'input': {'long': 'x' * 500, 'flag': True, 'count': 3.0, 'short': '123', 'none': None, 'list': [{'id': 'L1'}]},
               'activities': {}, 'vars': {}}
        fields, warnings = tracked_fields.evaluate([
            {'name': 'long', 'expression': '${input.long}'}, {'name': 'flag', 'expression': '${input.flag}'},
            {'name': 'count', 'expression': '${input.count}'}, {'name': 'pin', 'expression': '${input.short}', 'mask': True},
            {'name': 'none', 'expression': '${input.none}'}, {'name': 'first', 'expression': '${input.list[0].id}'},
            {'name': 'last', 'expression': '${input.list[-1].id}'}, {'name': 'bad', 'expression': '${properties.x}'},
            {'name': 'obj', 'expression': '${input.list}'}], ctx)
        values = {field['name']: field for field in fields}
        self.assertEqual(len(values['long']['value']), tracked_fields.MAX_VALUE_CHARS)
        self.assertTrue(values['long']['truncated'])
        self.assertEqual(values['flag']['value'], 'true')
        self.assertEqual(values['count']['value'], '3')
        self.assertEqual(values['pin'], {'name': 'pin', 'value': '****', 'masked': True, 'hash': hashlib.sha256(b'123').hexdigest()})
        self.assertNotIn('none', values)
        self.assertEqual(values['first']['value'], 'L1')
        self.assertNotIn('last', values)  # negative indexes are not part of the reference syntax (a warning)
        self.assertEqual(len(warnings), 3, warnings)
        self.assertTrue(all('123' not in warning and 'x' * 20 not in warning for warning in warnings))
        # Thirty definitions: only the first MAX_FIELDS are evaluated.
        many, _ = tracked_fields.evaluate([{'name': f'f{i}', 'expression': '${input.short}'} for i in range(30)], ctx)
        self.assertEqual(len(many), tracked_fields.MAX_FIELDS)
        # Broken input never raises.
        self.assertEqual(tracked_fields.evaluate([object(), None, {'name': 'x'}], None)[0], [])


class ModelTests(unittest.TestCase):
    def test_old_projects_load_and_serialize_unchanged(self):
        value = project(fields=[]).model_dump(mode='json')
        self.assertNotIn('tracked_fields', value['tasks'][0])
        reloaded = Project.model_validate(value)
        self.assertEqual(reloaded.tasks[0].tracked_fields, [])

    def test_tracked_fields_round_trip_and_reject_bad_declarations(self):
        value = project().model_dump(mode='json')
        self.assertEqual(value['tasks'][0]['tracked_fields'][2], {'name': 'card', 'expression': '${input.card}', 'mask': True})
        self.assertNotIn('mask', value['tasks'][0]['tracked_fields'][0])
        self.assertEqual(Project.model_validate(value).tasks[0].tracked_fields[2].mask, True)
        with self.assertRaisesRegex(ValidationError, 'unique'):
            project(fields=[{'name': 'a', 'expression': '${input.a}'}, {'name': 'A', 'expression': '${input.b}'}])
        with self.assertRaises(ValidationError):
            TrackedField(name='bad name', expression='${input.a}')
        with self.assertRaises(ValidationError):
            project(fields=[{'name': f'f{i}', 'expression': '${input.a}'} for i in range(21)])


class RuntimeTests(unittest.TestCase):
    def test_run_records_fields_on_the_result_and_the_lifecycle_entry(self):
        result = asyncio.run(run(project()))
        self.assertEqual(result.status, 'completed')
        self.assertEqual(result.tracked_fields, expected_fields())
        finished = [entry for entry in result.logs if entry.get('kind') == 'lifecycle' and entry.get('durationMs') is not None]
        self.assertEqual(finished[-1]['trackedFields'], expected_fields())
        self.assertEqual(finished[-1]['taskId'], 'orders')
        warnings = [entry for entry in result.logs if entry.get('kind') == 'tracking']
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]['level'], 'WARN')
        self.assertIn('"whole"', warnings[0]['message'])
        dumped = json.dumps(result.model_dump(), default=str)
        self.assertNotIn('4111111111111111', json.dumps(result.tracked_fields))
        self.assertIn('tracked_fields', result.model_dump())
        del dumped

    def test_a_failed_job_still_records_available_fields(self):
        result = asyncio.run(run(project(fail=True)))
        self.assertEqual(result.status, 'failed')
        self.assertEqual([field['name'] for field in result.tracked_fields],
                         ['orderNumber', 'customerId', 'card', 'total', 'byName', 'shortForm'])
        finished = [entry for entry in result.logs if entry.get('kind') == 'lifecycle' and entry.get('level') == 'ERROR']
        self.assertTrue(finished[-1]['trackedFields'])

    def test_tasks_without_tracked_fields_produce_identical_logs_and_results(self):
        result = asyncio.run(run(project(fields=[])))
        self.assertEqual(result.tracked_fields, [])
        self.assertNotIn('tracked_fields', result.model_dump())
        self.assertFalse(any('trackedFields' in entry or entry.get('kind') == 'tracking' for entry in result.logs))

    def test_debug_matches_run_and_shows_live_values_while_paused(self):
        expected = asyncio.run(run(project())).tracked_fields
        for step in (False, True):
            with self.subTest(step=step):
                _manager, view, live = asyncio.run(debug(project(), step=step))
                self.assertEqual(view['status'], 'completed')
                self.assertEqual(view['trackedFields'], expected)
                completed = [entry for entry in view['logs'] if entry.get('kind') == 'lifecycle' and entry.get('trackedFields')]
                self.assertEqual(completed[-1]['trackedFields'], expected)
                if step:
                    self.assertTrue(live)  # paused after the first steps: input values are already known
        _manager, failed, _ = asyncio.run(debug(project(fail=True)))
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['trackedFields'], asyncio.run(run(project(fail=True))).tracked_fields)
        _manager, plain, _ = asyncio.run(debug(project(fields=[])))
        self.assertNotIn('trackedFields', plain)

    def test_studio_history_keeps_the_fields_of_run_and_debug(self):
        from app import execution_history, store
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(store, 'DATA_DIR', Path(folder)):
            try:
                value = project()
                result = asyncio.run(run(value))
                execution_history.save_run(value, value.tasks[0], 'local', result)
                _manager, view, _ = asyncio.run(debug(value))
                state = {'project': value, 'entryTaskId': 'orders', 'trace': SimpleNamespace(events=[], sequence=0, capture=True, started_at=''),
                         'logs': view['logs'], 'id': 'debug-1', 'status': 'completed', 'environment': 'local',
                         'listenerMode': False, 'trackedFields': view['trackedFields']}
                execution_history.save_debug(state)
                listed = {item['mode']: item for item in execution_history.list_executions(value.id)}
                self.assertEqual(listed['run']['trackedFields'], expected_fields())
                self.assertEqual(listed['debug']['trackedFields'], expected_fields())
                self.assertEqual(execution_history.get_execution(value.id, result.run_id)['trackedFields'], expected_fields())
            finally:
                execution_history.close()


class FailedJobCaptureTests(unittest.TestCase):
    def test_engine_failed_job_records_carry_tracked_fields(self):
        from app.raw_python_support.runtime_ops import RuntimeOps
        result = asyncio.run(run(project(fail=True)))
        with tempfile.TemporaryDirectory() as folder:
            ops = RuntimeOps(None, folder)
            ops.capture_failure(project().tasks[0], None, PAYLOAD, result, 'task')
            record = json.loads(next(Path(folder).glob('*.json')).read_text(encoding='utf-8'))
        self.assertEqual(record['trackedFields'], result.tracked_fields)
        with tempfile.TemporaryDirectory() as folder:
            RuntimeOps(None, folder).capture_failure(project().tasks[0], None, PAYLOAD, asyncio.run(run(project(fields=[], fail=True))), 'task')
            self.assertNotIn('trackedFields', json.loads(next(Path(folder).glob('*.json')).read_text(encoding='utf-8')))


EXPORT_SCRIPT = r'''
import asyncio, importlib, json, logging, os, sys
module = importlib.import_module(sys.argv[1])
async def main():
    result = await module.run(json.loads(sys.argv[2]))
    import application.main as engine
    os.environ['MINA_DEPLOYMENT_ID'] = 'd-1'
    captured = []
    class Capture(logging.Handler):
        def emit(self, record):
            captured.append((record.name, record.getMessage()))
    engine.LOG.setLevel(logging.ERROR)  # a quiet deployment log level must not hide business keys
    engine.LOG.addHandler(Capture())
    engine.LOG.propagate = False
    engine._record(result)
    timing = [json.loads(message) for name, message in captured if name.endswith('.timing')]
    return {'status': result.status, 'tracked': result.tracked_fields,
            'lifecycle': [entry for entry in timing if entry.get('kind') == 'lifecycle']}
print(json.dumps(asyncio.run(main())))
'''


class ExportedEngineTests(unittest.TestCase):
    def test_exported_engine_records_the_same_fields_as_run(self):
        from app.raw_python import _identifier, engine_python_files
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as folder:
                value = project(fail=fail)
                files = engine_python_files(value.model_dump(mode='json'), {'local': []})
                self.assertIn('application/engine/tracked_fields.py', files)
                self.assertIn(b"tracked_fields=[", files[next(name for name in files if name.startswith('application/tasks/task_0'))])
                for name, body in files.items():
                    target = Path(folder, name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(body)
                home = Path(folder, 'home')
                home.mkdir()
                environment = {key: item for key, item in __import__('os').environ.items() if not key.startswith(('PYTHON', 'MINA_'))}
                environment.update(HOME=str(home), USERPROFILE=str(home), MINA_DATA_DIR=str(Path(folder, 'data')))
                completed = subprocess.run([sys.executable, '-E', '-c', EXPORT_SCRIPT, f'application.tasks.task_0_{_identifier("orders")}',
                                            json.dumps(PAYLOAD)], cwd=folder, capture_output=True, text=True, encoding='utf-8',
                                           timeout=600, env=environment)
                self.assertEqual(completed.returncode, 0, completed.stderr[-3000:])
                engine = json.loads(completed.stdout.strip().splitlines()[-1])
                expected = asyncio.run(run(project(fail=fail)))
                self.assertEqual(engine['status'], expected.status)
                self.assertEqual(engine['tracked'], expected.tracked_fields)
                self.assertEqual(engine['lifecycle'][-1]['trackedFields'], expected.tracked_fields)

    def test_old_exports_are_unchanged_without_tracked_fields(self):
        from app.raw_python import engine_python_files
        files = engine_python_files(project(fields=[]).model_dump(mode='json'), {'local': []})
        task_source = files[next(name for name in files if name.startswith('application/tasks/task_0'))]
        self.assertNotIn(b'tracked_fields', task_source)


class WorkerTelemetryTests(unittest.TestCase):
    def test_worker_log_lines_feed_the_control_plane_collectors(self):
        sys.path.insert(0, str(ROOT))
        try:
            from administrator.app.activity_metric_wire import read_batch
        finally:
            sys.path.remove(str(ROOT))
        result = asyncio.run(run(project()))
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder, 'instance.log')
            log.write_text('\n'.join(json.dumps({'projectId': 'p', **entry}, default=str) for entry in result.logs) + '\n', encoding='utf-8')
            batch = read_batch(log, 'w-1', {})
        events = [event for event in batch['events'] if event['kind'] == 'tracked']
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['correlationId'], result.correlation_id)
        self.assertEqual(events[0]['taskId'], 'orders')
        self.assertFalse(events[0]['failed'])
        self.assertEqual([field['name'] for field in events[0]['fields']], [field['name'] for field in expected_fields()])
        self.assertNotIn('4111111111111111', json.dumps(events))


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    unittest.main()
