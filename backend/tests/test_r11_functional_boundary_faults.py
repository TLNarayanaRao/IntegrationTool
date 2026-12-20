"""Faults raised after an activity completes reach group handlers and Catch.

Choosing the next transition and leaving a group happen after the activity
succeeded: a transition condition that fails, a While condition that fails on
re-evaluation, a Repeat that exceeds ``maxIterations`` (GROUP_ITERATION_LIMIT)
and a JDBC Transaction whose commit fails at group exit. These faults escaped
the per-activity error handling, so they failed the job even when a Catch or
a scope fault handler was configured.

Each case runs through the parity matrix (Run, the four Debug modes and the
exported engine) so all paths route the fault identically, and the agreed
answers are pinned so the paths cannot agree on a wrong one.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.models import GroupDefinition, Project, SharedResource, TaskVariable
from app.runtime import WorkflowRuntime
from backend.tests.test_execution_parity_matrix import act, assign, edge, matrix, task

CAUGHT = {'type': '${context.error.type}', 'message': '${context.error.message}', 'activity': '${context.error.activityId}'}


def fk_resource(folder: Path) -> SharedResource:
    database = folder / 'boundary.sqlite'
    connection = sqlite3.connect(database)
    connection.executescript(
        'create table parent (id integer primary key);'
        'create table child (id integer, pid integer references parent(id) deferrable initially deferred);')
    connection.commit()
    connection.close()
    return SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(database)})


def boundary_project(folder: Path) -> Project:
    catch = [act('catch', 'catch'), act('caught', 'end', inputMappings=CAUGHT)]
    tasks = [
        # A transition condition that fails (unknown lookup table).
        task('condition', [act('start', 'start'), act('a', 'basic', operation='empty'), act('end', 'end'), *catch],
             [edge('start', 'a'), edge('a', 'end', 'success_condition', 'requireLookup("x", "nosuch") = "y"'),
              edge('a', 'end', 'success_no_match'), edge('catch', 'caught')]),
        # A Repeat that exceeds its maximum iterations.
        task('limit', [act('start', 'start'), act('a', 'basic', operation='empty'), act('end', 'end'), *catch],
             [edge('start', 'a'), edge('a', 'end'), edge('catch', 'caught')],
             groups=[GroupDefinition(id='rep', type='repeat', name='Rep', member_activity_ids=['a'],
                                     config={'count': 50, 'maxIterations': 3})]),
        # A While condition that fails when it is evaluated again.
        task('while', [act('start', 'start'), assign('a', 'flag', '"bad"'), act('end', 'end'), *catch],
             [edge('start', 'a'), edge('a', 'end'), edge('catch', 'caught')],
             task_variables=[TaskVariable(name='flag', data_type='string', value='ok')],
             groups=[GroupDefinition(id='w', type='while', name='W', member_activity_ids=['a'],
                                     config={'condition': 'requireLookup(${vars.flag}, "gate") = "go"'})]),
        # A JDBC Transaction whose commit fails (a deferred foreign key) at group exit.
        task('commit', [act('start', 'start'),
                        act('fk', 'jdbc', operation='direct', resourceId='db', sql='PRAGMA foreign_keys = ON'),
                        act('ins', 'jdbc', operation='insert', resourceId='db', sql='insert into child(id, pid) values (1, 99)'),
                        act('end', 'end'), *catch],
             [edge('start', 'fk'), edge('fk', 'ins'), edge('ins', 'end'), edge('catch', 'caught')],
             groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx', member_activity_ids=['fk', 'ins'],
                                     config={'resourceId': 'db'})]),
        # A scope fault handler handles a failing transition inside the scope.
        task('scoped', [act('start', 'start'), act('a', 'basic', operation='empty'), act('b', 'basic', operation='empty'),
                        act('end', 'end', inputMappings={'handled': '${context.error.type}'}), *catch],
             [edge('start', 'a'), edge('a', 'b', 'success_condition', 'requireLookup("x", "nosuch") = "y"'),
              edge('a', 'b', 'success_no_match'), edge('b', 'end'), edge('catch', 'caught')],
             groups=[GroupDefinition(id='sc', type='scope', name='Sc', member_activity_ids=['a', 'b'],
                                     config={'faultHandlers': [{'types': [], 'action': 'continue'}]})]),
        # No handler: the job fails with the boundary fault.
        task('unhandled', [act('start', 'start'), act('a', 'basic', operation='empty'), act('end', 'end')],
             [edge('start', 'a'), edge('a', 'end')],
             groups=[GroupDefinition(id='rep', type='repeat', name='Rep', member_activity_ids=['a'],
                                     config={'count': 50, 'maxIterations': 2})]),
    ]
    return Project(id='boundary-faults', name='Boundary Faults', tasks=tasks, resources=[fk_resource(folder)],
                   lookup_tables={'gate': {'*': {'ok': 'go'}}}, active_environment='local')


CASES = [('condition', {}), ('limit', {}), ('while', {}), ('commit', {}), ('scoped', {}), ('unhandled', {})]


class BoundaryFaultParity(unittest.TestCase):
    maxDiff = None

    def test_boundary_faults_reach_catch_and_group_handlers_in_every_path(self):
        ran, effects = matrix(self, 'boundary-faults', boundary_project, CASES)
        results = dict(zip((task_id for task_id, _ in CASES), ran))
        for task_id in ('condition', 'limit', 'while', 'commit'):
            with self.subTest(task=task_id):
                self.assertEqual(results[task_id]['status'], 'completed', results[task_id])
        self.assertEqual(results['limit']['output']['type'], 'GROUP_ITERATION_LIMIT')
        self.assertEqual(results['limit']['output']['activity'], 'a')
        self.assertIn('nosuch', results['condition']['output']['message'])
        self.assertIn('FOREIGN KEY', results['commit']['output']['message'])
        self.assertEqual(results['commit']['output']['type'], 'JDBCTransactionException')
        self.assertEqual(results['commit']['output']['activity'], 'ins')
        # The commit was rolled back.
        self.assertEqual(effects['boundary.sqlite']['child'], [])
        # The scope handler, not the Catch, handled the fault inside the scope.
        self.assertEqual(results['scoped']['status'], 'completed', results['scoped'])
        self.assertIn('handled', results['scoped']['output'])
        self.assertEqual(results['unhandled']['status'], 'failed')

    def test_debug_listener_routes_a_failing_condition_after_the_event_to_catch(self):
        from app.debugger import DebugManager
        activities = [act('start', 'timer', operation='schedule'), act('end', 'end'), act('catch', 'catch'),
                      act('caught', 'end', inputMappings=CAUGHT)]
        listener = task('listen', activities,
                        [edge('start', 'end', 'success_condition', 'requireLookup("x", "nosuch") = "y"'),
                         edge('start', 'end', 'success_no_match'), edge('catch', 'caught')])
        project = Project(id='listener-boundary', name='Listener', tasks=[listener], active_environment='local')

        async def scenario():
            manager = DebugManager(WorkflowRuntime())
            session = manager.start(project, 'listen', {}, {}, {}, [], pause_on_error=False)['sessionId']
            try:
                return await manager.trigger_event(session, {'marker': 'one'})
            finally:
                await manager.stop(session)
        view = asyncio.run(scenario())
        self.assertEqual(view['output']['activity'], 'start', view['output'])
        self.assertIn('nosuch', view['output']['message'])

    def test_failed_task_error_record_carries_the_fault_type(self):
        async def scenario(folder):
            project = boundary_project(folder)
            definition = next(item for item in project.tasks if item.id == 'unhandled')
            return await WorkflowRuntime().run(definition, {}, {item.id: item for item in project.resources}, {},
                                               project=project, environment='local')
        with tempfile.TemporaryDirectory() as folder:
            result = asyncio.run(scenario(Path(folder)))
        self.assertEqual(result.status, 'failed')
        error = result.task_outputs['unhandled']['error']
        self.assertEqual(error['type'], 'GROUP_ITERATION_LIMIT', json.dumps(error))
        self.assertEqual(error['activityId'], 'a')


if __name__ == '__main__':
    unittest.main()
