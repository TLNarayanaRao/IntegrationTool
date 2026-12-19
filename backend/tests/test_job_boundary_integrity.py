"""Isolation across jobs, including failed and cancelled transaction boundaries."""
import asyncio
import sqlite3
import subprocess
import sys
from zipfile import ZipFile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.ai_activity_catalog import PALETTE
from app.debugger import DebugManager
from app.models import Activity, Project, SharedResource
from app.runtime import WorkflowRuntime
from app.raw_python import engine_python_files
from backend.tests.test_group_operations import project_for
from backend.tests import test_python_mapper_parity as parity


def timer_project():
    project = parity.PythonMapperParityTests().project(input_mappings={'result.marker': '${input.marker}'})
    project['tasks'][0]['activities'][0].update(type='timer', config={'operation': 'schedule'})
    return Project.model_validate(project)


class JobBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_each_catalog_operation_has_an_isolated_job_boundary(self):
        # Substitute only the probe's operation to test orchestration without
        # sending messages or writing files to a configured external provider.
        class ProbeRuntime(WorkflowRuntime):
            async def execute(self, activity, ctx):
                if activity.id == 'probe':
                    return {'marker': ctx['input']['marker']}
                return await super().execute(activity, ctx)

        runtime = ProbeRuntime()
        state = {'activities': {}, 'tasks': {}}
        capture = {}
        next_job = Project.model_validate(parity.PythonMapperParityTests().project(
            input_mappings={'result.marker': '${input.marker}', 'result.old': '${activities.probe.output.marker}'}))
        for row in PALETTE:
            with self.subTest(activity=row['label']):
                task = next_job.tasks[0].model_copy(deep=True)
                task.id = 'previous'
                task.activities = [Activity(id='probe', name='Probe', type=row['type'],
                                            config={'operation': row['operation']})]
                task.transitions = []
                first = await runtime.run(task, {'marker': 'old'}, entry_activity_id='probe',
                                          execution_state=state, project=next_job)
                self.assertEqual(first.status, 'completed', first.logs)
                capture['httpStatus'] = 502
                second = await runtime.run(next_job.tasks[0], {'marker': 'new'}, execution_state=state,
                                           execution_capture=capture, project=next_job)
                # A reference to a value the job never produced is absent (null), never the previous job's value.
                self.assertEqual(second.output, {'marker': 'new', 'old': None})
                self.assertNotIn('previous', second.task_outputs)
                self.assertNotIn('probe', second.activity_outputs)
                self.assertEqual(first.activity_outputs['probe']['output']['marker'], 'old')
                self.assertNotIn('httpStatus', capture)
                self.assertFalse(runtime._active_execution)
                self.assertFalse(runtime._active_activity)

    async def test_idle_watches_do_not_reuse_inspection_history(self):
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(timer_project(), 'main', {}, {}, {}, [],
                                watches=['${activities.Start.output.marker}', '${tasks.main.input.marker}'])['sessionId']
        for marker in ('first', 'second'):
            view = await manager.trigger_event(session, {'marker': marker})
            self.assertEqual(view['status'], 'listening')
            self.assertEqual(view['output'], {'marker': marker})
            self.assertEqual(view['activityOutputs']['Start']['output']['marker'], marker)
            self.assertEqual([v['value'] for v in view['watchValues']], ['', ''])
        stopped = await manager.stop(session)
        self.assertFalse(stopped['activityOutputs'])
        self.assertFalse(stopped['taskOutputs'])
        self.assertFalse(manager.sessions[session]['frames'])

    async def test_bad_listener_condition_releases_delivery_before_next_job(self):
        runtime = WorkflowRuntime()
        manager = DebugManager(runtime)
        project = timer_project()
        edge = project.tasks[0].transitions[0]
        edge.type, edge.condition = 'success_condition', '('
        session = manager.start(project, 'main', {}, {}, {}, [])['sessionId']
        release = Mock()
        token = runtime.register_acknowledgement('kafka', 'one', release=release)
        with self.assertRaises(ValueError):
            await manager.trigger_event(session, {'ackId': token, 'marker': 'failed'})
        release.assert_called_once_with()
        self.assertFalse(runtime.acknowledgements)
        self.assertFalse(manager.sessions[session]['deliveryScope'])
        edge.type = 'success'
        next_view = await manager.trigger_event(session, {'marker': 'clean'})
        self.assertEqual(next_view['output'], {'marker': 'clean'})
        await manager.stop(session)

    async def test_commit_error_closes_once_and_restores_scope(self):
        runtime = WorkflowRuntime()
        project = project_for('transaction_jdbc', {'resourceId': 'db'})
        db = SharedResource(id='db', name='Database', type='jdbc', config={})
        connection = Mock()
        connection.commit.side_effect = RuntimeError('commit failed')
        with patch('app.runtime.jdbc_adapter.connect', return_value=connection):
            result = await runtime.run(project.tasks[0], {}, resources={'db': db}, project=project)
        self.assertEqual(result.status, 'failed')
        connection.commit.assert_called_once()
        connection.rollback.assert_called_once()
        connection.close.assert_called_once()
        self.assertFalse(runtime._active_execution)

    async def test_cancel_while_opening_closes_late_session(self):
        runtime = WorkflowRuntime()
        project = project_for('transaction_jdbc', {'resourceId': 'db'})
        db = SharedResource(id='db', name='Database', type='jdbc', config={})
        connection = Mock()
        entered, resume = threading.Event(), threading.Event()

        def connect(_):
            entered.set()
            resume.wait(5)
            return connection

        with patch('app.runtime.jdbc_adapter.connect', side_effect=connect):
            job = asyncio.create_task(runtime.run(project.tasks[0], {}, resources={'db': db}, project=project))
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            job.cancel()
            await asyncio.sleep(0)
            resume.set()
            with self.assertRaises(asyncio.CancelledError):
                await job
        connection.close.assert_called_once()
        connection.commit.assert_not_called()
        self.assertFalse(runtime._active_execution)

    async def test_concurrent_job_lock_and_sqlite_rollback(self):
        runtime = WorkflowRuntime()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.db'
            connection = sqlite3.connect(path)
            connection.execute('create table events (id integer primary key)')
            db = SharedResource(id='db', name='Database', type='jdbc', config={'driver': 'sqlite', 'url': str(path)})
            project = project_for('transaction_jdbc', {'resourceId': 'db'})
            task = project.tasks[0]
            task.activities[1] = Activity(id='first', type='jdbc', name='Insert', config={
                'operation': 'insert', 'resourceId': 'db', 'sql': 'insert into events values (?)',
                'inputMappings': {'parameters': '${input.params}'}})
            try:
                for value, status in [(1, 'completed'), (1, 'failed'), (2, 'completed')]:
                    result = await runtime.run(task, {'params': [value]}, resources={'db': db}, project=project)
                    self.assertEqual(result.status, status, result.logs)
                self.assertEqual(connection.execute('select id from events order by id').fetchall(), [(1,), (2,)])
            finally:
                connection.close()
        project = project_for('critical_section', {'lockName': '${input.key}'})
        project.tasks[0].activities[1].config.update(operation='sleep', duration=1)
        jobs = await asyncio.gather(*(runtime.run(project.tasks[0], {'key': str(i % 8)}, project=project)
                                      for i in range(32)))
        self.assertTrue(all(job.status == 'completed' for job in jobs))
        self.assertFalse(runtime.group_locks)
        self.assertFalse(runtime._active_execution)


    async def test_conditional_child_output_cannot_cross_jobs(self):
        check = parity.PythonMapperParityTests()
        project = check.project(input_mappings={
            'result.id': '${input.marker}', 'result.selected': '${activities.Compose.output.selected}'})
        main = project['tasks'][0]
        main['activities'].insert(1, dict(id='Call', name='Call', type='call_task',
            config={'taskId': 'child', 'inputMappings': {'payload': '${input}'}}))
        main['transitions'] = [
            dict(id='take', source='Start', target='Call', type='success_condition', condition='${input.include} = true'),
            dict(id='skip', source='Start', target='End', type='success_no_match'),
            dict(id='finish', source='Call', target='End')]
        project['tasks'].append(dict(id='child', name='Child', kind='subtask', activities=[
            dict(id='Enter', name='Enter', type='start', config={}),
            dict(id='Compose', name='Compose', type='mapper',
                 config={'mappings': [{'target': 'selected', 'source': '${input.marker}'}]}),
            dict(id='Leave', name='Leave', type='end', config={})],
            transitions=[dict(id='a', source='Enter', target='Compose'), dict(id='b', source='Compose', target='Leave')]))
        model = Project.model_validate(project)
        runtime = WorkflowRuntime()
        manager = DebugManager(runtime)
        shared = {'tasks': {}, 'activities': {}}
        async def check_job(index):
            marker = str(index)
            payload = dict(marker=marker, include=index % 2 == 0)
            expected = {'id': marker, 'selected': marker if payload['include'] else None}
            result = await runtime.run(model.tasks[0], payload, project=model, execution_state=shared)
            self.assertEqual(result.output, expected, result.logs)
            session = manager.start(model, 'main', payload, {}, {}, [])['sessionId']
            view = await manager.action(session, 'continue')
            self.assertEqual(view['output'], expected, view['logs'])
            self.assertEqual('child' in result.task_outputs, payload['include'])
            self.assertEqual('child' in view['taskOutputs'], payload['include'])

        await asyncio.gather(*(check_job(i) for i in range(24)))
        self.assertFalse(runtime._active_execution)
        self.assertFalse(runtime._active_activity)
        self.assertFalse(runtime.acknowledgements)

        script = '''
import asyncio, sys
sys.path.insert(0, sys.argv[1])
from application.main import run_task
async def verify():
    async def check_job(index):
        marker = str(index)
        include = index % 2 == 0
        result = await run_task('main', dict(marker=marker, include=include))
        assert result == {'id':marker, 'selected':marker if include else None}, result
    await asyncio.gather(*(check_job(i) for i in range(24)))
asyncio.run(verify())
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / 'boundary.pympkg'
            extracted = root / 'extracted'
            with ZipFile(archive, 'w') as bundle:
                for name, body in engine_python_files(project, {'local': []}).items():
                    bundle.writestr(name, body)
                    path = extracted / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(body)
            for target in (extracted, archive):
                run = await asyncio.to_thread(subprocess.run, [sys.executable, '-c', script, str(target)],
                                              cwd=root, capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
