"""Studio Run/Debug features: Debug with mocks, skip / set next activity, pause on chosen
error types, run comparison snapshots, MYPYUnit assertion kinds and project versions."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import execution_history, project_versions, store
from app.debugger import DebugManager
from app.models import Activity, Project, TaskDefinition, Transition
from app.mypyunit import assert_logs, assert_value, check_case, debug_mock_table, run_case, validate_suite
from app.runtime import WorkflowRuntime


def flow(*activities, catch=False):
    steps = [Activity(id='start', type='start', name='Start'), *activities, Activity(id='end', type='end', name='End')]
    edges = [Transition(id=f'e{index}', source=left.id, target=right.id)
             for index, (left, right) in enumerate(zip(steps, steps[1:]))]
    if catch:
        steps.append(Activity(id='catch', type='catch', name='Catch', config={'catchAll': True}))
        steps.append(Activity(id='handled', type='end', name='Handled'))
        edges.append(Transition(id='c', source='catch', target='handled'))
    return TaskDefinition(id='t', name='Orders', kind='starter', activities=steps, transitions=edges)


def thrower(activity_id='send', error_type='ConnectorFault'):
    # Stands in for a live connector: executing it always fails.
    return Activity(id=activity_id, type='throw', name='Send Order', config={'message': 'live call', 'errorType': error_type})


def parser(activity_id='parse'):
    return Activity(id=activity_id, type='json', name='Parse', config={'operation': 'parse', 'jsonString': '{"n": 1}'})


def project(*activities, suites=None, catch=False):
    return Project(id='p', name='P', tasks=[flow(*activities, catch=catch)], test_suites=suites or {})


SUITE = {'Orders': {'cases': [
    {'name': 'ok', 'task': 't', 'expected': {'sent': True},
     'mocks': [{'task': 't', 'activity': 'send', 'output': {'sent': True}}]},
    {'name': 'retry', 'task': 't', 'expectedStatus': 'failed',
     'mocks': [{'task': 't', 'activity': 'send', 'sequence': [{'fault': {'message': 'down', 'type': 'Timeout'}}]}]},
]}}


def run(coroutine):
    return asyncio.run(coroutine)


class DebugWithMocks(unittest.TestCase):
    def continue_with(self, item, **options):
        async def scenario():
            manager = DebugManager(WorkflowRuntime())
            table = debug_mock_table(item, 'Orders', options.pop('case', None)) if options.pop('mock', True) else None
            session = manager.start(item, 't', {}, {}, {}, [], 'local', pause_on_error=False, mocks=table,
                                    mock_label='Orders', **options)['sessionId']
            return await manager.action(session, 'continue')
        return run(scenario())

    def test_mocked_activity_is_not_executed_and_its_output_is_used(self):
        view = self.continue_with(project(thrower(), suites=SUITE), case=1)
        self.assertEqual(view['status'], 'completed')
        self.assertEqual(view['activityOutputs']['send']['output'], {'sent': True})
        self.assertEqual(view['debugMocks']['used'], 1)
        self.assertTrue(any('Mock output from Orders' in entry['message'] for entry in view['logs']))

    def test_mock_fault_is_raised_like_the_activity_failing(self):
        view = self.continue_with(project(thrower(), suites=SUITE, catch=True), case=2)
        self.assertEqual(view['status'], 'completed')
        self.assertEqual(view['lastException']['type'], 'Timeout')

    def test_without_mocks_the_live_activity_runs(self):
        view = self.continue_with(project(thrower(), suites=SUITE), mock=False)
        self.assertEqual(view['status'], 'failed')

    def test_mock_only_blocks_unmocked_connector_activities(self):
        view = self.continue_with(project(parser(), thrower(), suites=SUITE), case=1, mock_only=True)
        self.assertEqual(view['status'], 'completed')  # a parser only works in memory
        call = Activity(id='call', type='http', name='Call', config={'operation': 'request', 'url': 'http://127.0.0.1:9/'})
        view = self.continue_with(project(call, thrower(), suites=SUITE), case=1, mock_only=True)
        self.assertEqual(view['status'], 'failed')
        self.assertTrue(any('blocked Call' in entry['message'] for entry in view['logs']), view['logs'][-3:])

    def test_suite_selection_is_validated(self):
        item = project(thrower(), suites=SUITE)
        with self.assertRaisesRegex(ValueError, 'not found'):
            debug_mock_table(item, 'Missing')
        with self.assertRaisesRegex(ValueError, 'case from 1 to 2'):
            debug_mock_table(item, 'Orders', 3)
        bad = project(thrower(), suites={'Bad': {'cases': [{'task': 't', 'mocks': [{'task': 't', 'activity': 'send'}]}]}})
        with self.assertRaisesRegex(ValueError, 'exactly one output or fault'):
            debug_mock_table(bad, 'Bad')
        # Without a case number the first mock row for an activity wins.
        self.assertEqual(debug_mock_table(item, 'Orders')[('t', 'send')], {'task': 't', 'activity': 'send', 'output': {'sent': True}})


class SkipAndSetNext(unittest.TestCase):
    def session(self, item, breakpoints=('send',)):
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(item, 't', {'order': 7}, {}, {}, list(breakpoints), 'local', pause_on_error=False)['sessionId']
        return manager, session

    def test_skip_passes_the_payload_through_without_executing(self):
        async def scenario():
            manager, session = self.session(project(thrower()))
            view = await manager.action(session, 'continue')
            self.assertEqual(view['currentActivityId'], 'send')
            view = await manager.action(session, 'skip_activity')
            self.assertEqual(view['currentActivityId'], 'end')
            self.assertEqual(view['activityOutputs']['send']['output'], {'order': 7})
            return await manager.action(session, 'continue')
        view = run(scenario())
        self.assertEqual(view['status'], 'completed')
        self.assertTrue(any('Activity skipped' in entry['message'] for entry in view['logs']))

    def test_set_next_moves_without_executing(self):
        async def scenario():
            manager, session = self.session(project(parser(), thrower()), breakpoints=('parse',))
            await manager.action(session, 'continue')
            view = await manager.action(session, 'set_next', {'activity_id': 'end'})
            self.assertEqual(view['currentActivityId'], 'end')
            self.assertEqual(view['pauseReason'], 'set-next:end')
            return await manager.action(session, 'continue')
        view = run(scenario())
        self.assertEqual(view['status'], 'completed')
        self.assertNotIn('send', view['activityOutputs'])
        self.assertNotIn('parse', view['activityOutputs'])

    def test_set_next_rejects_other_tasks_unknown_targets_and_running_sessions(self):
        async def scenario():
            manager, session = self.session(project(parser()), breakpoints=('parse',))
            errors = []
            for options in ({'activity_id': 'missing'}, {'activity_id': 'end', 'task_id': 'other'}):
                try:
                    await manager.action(session, 'set_next', options)
                except ValueError as error:
                    errors.append(str(error))
            manager.sessions[session]['status'] = 'running'
            try:
                await manager.action(session, 'set_next', {'activity_id': 'end'})
            except ValueError as error:
                errors.append(str(error))
            return errors
        errors = run(scenario())
        self.assertEqual(len(errors), 3, errors)
        self.assertIn('Pause the debugger', errors[2])


class PauseOnErrorTypes(unittest.TestCase):
    def pause_reason(self, error_types, error_type='ConnectorFault', catch=True):
        async def scenario():
            manager = DebugManager(WorkflowRuntime())
            session = manager.start(project(thrower(error_type=error_type), catch=catch), 't', {}, {}, {}, [], 'local',
                                    pause_on_error=True, pause_error_types=error_types)['sessionId']
            manager.sessions[session]['pauseOnUnhandled'] = True
            return await manager.action(session, 'continue')
        view = run(scenario())
        return view['status'], view['pauseReason']

    def test_only_selected_fault_types_pause(self):
        self.assertEqual(self.pause_reason([]), ('paused', 'exception'))
        self.assertEqual(self.pause_reason(['connectorfault']), ('paused', 'exception'))
        self.assertEqual(self.pause_reason(['Timeout'])[0], 'completed')

    def test_unhandled_errors_follow_the_same_filter(self):
        self.assertEqual(self.pause_reason(['ConnectorFault'], catch=False), ('paused', 'unhandled-exception'))
        self.assertEqual(self.pause_reason(['Timeout'], catch=False)[0], 'failed')

    def test_configure_validates_and_reports_types(self):
        async def scenario():
            manager = DebugManager(WorkflowRuntime())
            session = manager.start(project(), 't', {}, {}, {}, [], 'local')['sessionId']
            view = await manager.action(session, 'configure', {'pause_error_types': [' Timeout ', 'timeout', '']})
            with self.assertRaises(ValueError):
                await manager.action(session, 'configure', {'pause_error_types': ['x' * 201]})
            return view
        self.assertEqual(run(scenario())['pauseErrorTypes'], ['Timeout'])


class MypyUnitAssertionKinds(unittest.TestCase):
    DOC = {'name': 'Order 42', 'items': [1, {'sku': 'A'}], 'total': 12.5, 'count': 3, 'meta': {'k': None}}

    def check(self, rule):
        return assert_value(self.DOC, rule)

    def test_value_checks(self):
        self.assertTrue(self.check({'path': '/name', 'contains': 'der 4'}))
        self.assertTrue(self.check({'path': '/items', 'contains': {'sku': 'A'}}))
        self.assertTrue(self.check({'path': '/meta', 'contains': 'k'}))
        self.assertFalse(self.check({'path': '/count', 'contains': '3'}))
        self.assertTrue(self.check({'path': '/name', 'matches': r'^Order \d+$'}))
        self.assertTrue(self.check({'path': '/count', 'matches': r'^3$'}))
        self.assertFalse(self.check({'path': '/meta', 'matches': '.*'}))
        self.assertTrue(self.check({'path': '/total', 'range': {'min': 10, 'max': 20}}))
        self.assertFalse(self.check({'path': '/total', 'range': {'max': 10}}))
        self.assertFalse(self.check({'path': '/name', 'range': {'min': 0}}))
        self.assertTrue(self.check({'path': '/count', 'type': 'integer'}))
        self.assertTrue(self.check({'path': '/count', 'type': 'number'}))
        self.assertTrue(self.check({'path': '/meta/k', 'type': 'null'}))
        self.assertFalse(self.check({'path': '/total', 'type': 'integer'}))
        self.assertTrue(self.check({'path': '/missing', 'exists': False}))
        self.assertFalse(self.check({'path': '/missing', 'contains': 'x'}))

    def test_log_checks(self):
        logs = [{'level': 'INFO', 'message': 'Order 42 accepted'}, {'level': 'WARN', 'message': 'slow partner'}]
        self.assertTrue(assert_logs(logs, {'on': 'log', 'level': 'info', 'contains': 'accepted'}))
        self.assertTrue(assert_logs(logs, {'on': 'log', 'level': 'WARNING', 'matches': 'slow'}))
        self.assertFalse(assert_logs(logs, {'on': 'log', 'level': 'ERROR'}))
        self.assertTrue(assert_logs(logs, {'on': 'log', 'level': 'ERROR', 'exists': False}))

    def test_suite_validation(self):
        item = project(parser())
        def validate(rule):
            return validate_suite(item, {'cases': [{'task': 't', 'assertions': [rule]}]})
        for rule in ({'path': '/a', 'contains': 'x'}, {'path': '/a', 'matches': 'a+'}, {'path': '/a', 'range': {'min': 1}},
                     {'path': '/a', 'type': 'array'}, {'on': 'log', 'level': 'ERROR', 'exists': False},
                     {'on': 'log', 'matches': 'order \\d+'}):
            with self.subTest(rule=rule):
                validate(rule)
        for rule in ({'path': '/a', 'contains': 'x', 'equals': 1}, {'path': '/a', 'matches': '('},
                     {'path': '/a', 'range': {'min': 5, 'max': 1}}, {'path': '/a', 'range': {'min': '1'}},
                     {'path': '/a', 'type': 'date'}, {'on': 'log'}, {'on': 'log', 'level': 'LOUD'},
                     {'on': 'log', 'level': 'INFO', 'path': '/a'}):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                validate(rule)

    def test_log_assertion_runs_against_the_case_logs(self):
        item = project(parser())
        case = validate_suite(item, {'cases': [{'task': 't', 'assertions': [
            {'path': '/n', 'range': {'min': 1, 'max': 1}},
            {'on': 'log', 'level': 'INFO', 'contains': 'Activity completed'},
            {'on': 'log', 'level': 'ERROR', 'exists': False},
            {'on': 'log', 'contains': 'never written'},
        ]}]})[0]
        for mode in ('Run', 'Debug'):
            with self.subTest(mode=mode):
                result = check_case(case, run(run_case(item, case, 'local', {}, mode, 5, mock_only=False)))
                self.assertEqual(result['errors'], ["Assertion 4 (log 'never written') was not logged"])


class RunComparisonSnapshots(unittest.TestCase):
    def test_snapshot_is_capped_and_scoped_to_project_tasks(self):
        names = {'t': ('Orders', {'a': 'A', 'b': 'B'})}
        outputs = {'t': {'activities': {'a': {'output': {'x': 1}}, 'b': {'output': 'y' * 20000}, 'c': {'name': 'no output'}}},
                   'library': {'activities': {'z': {'output': 1}}}}
        snapshot = execution_history.output_snapshot(outputs, names)
        self.assertEqual(snapshot['activities'][json.dumps(['t', 'a'])], {'output': {'x': 1}})
        large = snapshot['activities'][json.dumps(['t', 'b'])]
        self.assertTrue(large['truncated'])
        self.assertEqual(len(large['preview']), execution_history.OUTPUT_PREVIEW)
        self.assertEqual(len(snapshot['activities']), 2)
        with patch.object(execution_history, 'OUTPUT_TOTAL_LIMIT', 5):
            self.assertEqual(execution_history.output_snapshot(outputs, names)['omitted'], 2)

    def test_outputs_are_saved_only_when_requested(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(store, 'DATA_DIR', Path(folder)):
            try:
                item = project(parser())
                result = SimpleNamespace(run_id='r1', status='completed', started_at='', ended_at='', logs=[],
                                         task_outputs={'t': {'activities': {'parse': {'output': {'n': 1}}}}})
                execution_history.save_run(item, item.tasks[0], 'local', result)
                self.assertNotIn('outputs', execution_history.get_execution('p', 'r1'))
                result.run_id = 'r2'
                execution_history.save_run(item, item.tasks[0], 'local', result, retain_outputs=True)
                saved = execution_history.get_execution('p', 'r2')
                self.assertTrue(saved['outputsAvailable'])
                self.assertEqual(saved['outputs']['activities'][json.dumps(['t', 'parse'])], {'output': {'n': 1}})
            finally:
                execution_history.close()


class ProjectVersions(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        self.patches = [patch.object(store, 'DATA_DIR', root), patch.object(store, 'PROJECTS_DIR', root / 'projects'),
                        patch.object(store, 'LEGACY_DB', root / 'mina.db')]
        for item in self.patches:
            item.start()

    def tearDown(self):
        project_versions.close()
        for item in reversed(self.patches):
            item.stop()
        self.folder.cleanup()

    def document(self, name='P', activities=1):
        return {'id': 'p', 'name': name, 'tasks': [{'id': 't', 'activities': [{'id': f'a{i}'} for i in range(activities)]}],
                'resources': [], 'schemas': []}

    def test_saves_are_deduplicated_coalesced_and_pruned(self):
        with patch.dict(os.environ, {'MINA_PROJECT_VERSION_LIMIT': '3', 'MINA_PROJECT_VERSION_COALESCE_SECONDS': '60'}):
            first = project_versions.record('p', self.document(), autosave=True, now=1000)
            self.assertIsNone(project_versions.record('p', self.document(), autosave=True, now=1001))  # unchanged
            coalesced = project_versions.record('p', self.document(activities=2), autosave=True, now=1010)
            self.assertEqual(coalesced['id'], first['id'])
            self.assertEqual(coalesced['summary']['activities'], 2)
            for index in range(4):
                project_versions.record('p', self.document(name=f'P{index}'), now=2000 + index * 100)
            versions = project_versions.list_versions('p')
            self.assertEqual([item['summary']['name'] for item in versions], ['P3', 'P2', 'P1'])
            self.assertEqual(project_versions.get_version('p', versions[0]['id'])['project']['name'], 'P3')
            self.assertIsNone(project_versions.get_version('p', first['id']))

    def names(self):
        return [item['summary']['name'] for item in project_versions.list_versions('p')]

    def test_every_user_save_is_kept(self):
        for index, name in enumerate(('A', 'B', 'C')):
            project_versions.record('p', self.document(name=name), autosave=True, now=1000 + index * 20)
            project_versions.record('p', self.document(name=name), now=1002 + index * 20)
        project_versions.record('p', self.document(name='D'), autosave=True, now=1043)
        self.assertEqual(self.names(), ['D', 'C', 'B', 'A'])
        self.assertEqual([item['saved'] for item in project_versions.list_versions('p')], [False, True, True, True])

    def test_opening_a_task_or_undoing_an_edit_adds_no_version(self):
        project_versions.record('p', {**self.document(), 'active_task_id': 't'}, now=1000)
        self.assertIsNone(project_versions.record('p', {**self.document(), 'active_task_id': 'u', 'process': {'id': 'u'}}, autosave=True, now=1100))
        project_versions.record('p', self.document(name='Edit'), autosave=True, now=1200)
        self.assertEqual(self.names(), ['Edit', 'P'])
        self.assertIsNone(project_versions.record('p', self.document(), autosave=True, now=1205))
        self.assertEqual(self.names(), ['P'])

    def test_steady_editing_does_not_keep_replacing_one_version(self):
        # An edit every 20 seconds: each automatic version covers 30 seconds from its first edit.
        for index in range(6):
            project_versions.record('p', self.document(name=f'E{index}'), autosave=True, now=1000 + index * 20)
        self.assertEqual(self.names(), ['E5', 'E3', 'E1'])

    def test_automatic_versions_are_pruned_before_saved_ones(self):
        with patch.dict(os.environ, {'MINA_PROJECT_VERSION_LIMIT': '3'}):
            project_versions.record('p', self.document(name='Saved'), now=1000)
            for index in range(4):
                project_versions.record('p', self.document(name=f'A{index}'), autosave=True, now=2000 + index * 100)
            self.assertEqual(self.names(), ['A3', 'A2', 'Saved'])

    def test_a_history_from_an_earlier_release_is_still_read_and_extended(self):
        import sqlite3
        project_versions.record('p', self.document(name='Old'), autosave=True, now=1000)
        db = sqlite3.connect(store.DATA_DIR / 'project-versions.sqlite3')
        try:
            db.execute('ALTER TABLE versions DROP COLUMN started_at')
            db.commit()
        finally:
            db.close()
        project_versions.record('p', self.document(name='New'), autosave=True, now=1031)
        self.assertEqual(self.names(), ['New', 'Old'])

    def test_checkpoints_are_named_and_never_coalesced(self):
        project_versions.record('p', self.document(), now=1000)
        checkpoint = project_versions.record('p', self.document(), label='Before refactor', checkpoint=True, now=1001)
        self.assertTrue(checkpoint['checkpoint'])
        self.assertEqual(checkpoint['label'], 'Before refactor')
        after = project_versions.record('p', self.document(name='Q'), now=1002)
        self.assertNotEqual(after['id'], checkpoint['id'])
        with self.assertRaises(ValueError):
            project_versions.record('p', self.document(), checkpoint=True)
        project_versions.delete_project_versions('p')
        self.assertEqual(project_versions.list_versions('p'), [])

    def test_api_records_a_version_for_each_studio_save(self):
        from fastapi.testclient import TestClient
        from app.main import app
        client = TestClient(app)
        item = project(parser())
        store.save_project(item)
        saved = client.get('/api/projects/p').json()
        self.assertEqual(client.put('/api/projects/p', json={**saved, 'name': 'Renamed'}).status_code, 200)
        listed = client.get('/api/projects/p/versions').json()['versions']
        self.assertEqual(listed[0]['summary']['name'], 'Renamed')
        detail = client.get(f"/api/projects/p/versions/{listed[0]['id']}").json()
        self.assertEqual(detail['project']['name'], 'Renamed')
        checkpoint = client.post('/api/projects/p/versions', json={'label': 'Release 1'})
        self.assertEqual(checkpoint.status_code, 200, checkpoint.text)
        self.assertTrue(checkpoint.json()['checkpoint'])
        self.assertEqual(client.get('/api/projects/p/versions/missing').status_code, 404)
        self.assertEqual(client.get('/api/projects/nope/versions').status_code, 404)


if __name__ == '__main__':
    unittest.main()
