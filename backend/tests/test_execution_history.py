import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import execution_history, main, store
from app.models import Project


def project(project_id, task):
    return Project.model_validate({'id': project_id, 'name': project_id, 'active_task_id': task['id'], 'tasks': [task]})


@contextmanager
def isolated_history():
    with tempfile.TemporaryDirectory() as tmp, patch.object(store, 'DATA_DIR', Path(tmp)):
        try:
            yield
        finally:
            execution_history.close()


class ExecutionHistoryTests(unittest.TestCase):
    def test_run_debug_paths_failure_and_replay_are_project_scoped(self):
        task = {'id': 'orders', 'name': 'Orders', 'kind': 'starter', 'activities': [
            {'id': 'start', 'name': 'Start', 'type': 'start'},
            {'id': 'reject', 'name': 'Reject', 'type': 'throw', 'config': {'message': 'Order rejected'}},
            {'id': 'end', 'name': 'End', 'type': 'end'}],
            'transitions': [{'id': 'reject-edge', 'source': 'start', 'target': 'reject', 'type': 'success_condition',
                             'condition': '${input.reject} = true', 'label': 'Invalid order'},
                            {'id': 'accept-edge', 'source': 'start', 'target': 'end', 'type': 'success_no_match'}]}
        model = project('history-orders', task)
        other = project('other-project', task)
        route = f'/api/projects/{model.id}'
        original = {'task_id': 'orders', 'input': {'reject': True, 'orderId': 7}, 'retain_history_input': True}
        with isolated_history(), \
                patch.object(main, 'get_project', side_effect={model.id: model, other.id: other}.get), \
                patch.object(main, 'append_project_logs'), TestClient(main.app) as client:
            run = client.post(f'{route}/run', json=original)
            self.assertEqual(run.status_code, 200, run.text)
            self.assertEqual(run.json()['status'], 'failed')
            started = client.post(f'{route}/debug', json={**original, 'pause_at_entry': True}).json()
            debug_id = started['sessionId']
            debug = client.post(f'/api/debug/{debug_id}/action', json={'action': 'continue'}).json()
            self.assertEqual(debug['status'], 'failed')

            summaries = client.get(f'{route}/execution-history').json()['executions']
            self.assertEqual([row['mode'] for row in summaries], ['debug', 'run'])
            self.assertNotIn('replay', summaries[0])
            for summary in summaries:
                url = f"{route}/execution-history/{summary['id']}"
                response = client.get(url)
                self.assertEqual(response.headers['cache-control'], 'no-store')
                entry = response.json()
                self.assertEqual(entry['failure']['activityId'], 'reject')
                self.assertEqual(entry['replay']['input'], original['input'])
                edge, = [event for event in entry['path'] if event.get('transitionId')]
                self.assertEqual((edge['transitionId'], edge['targetName']), ('reject-edge', 'Reject'))
                self.assertEqual(client.get(url.replace(model.id, other.id)).status_code, 404)

            rerun = client.post(f'{route}/run', json={**original, 'input': entry['replay']['input'], 'retain_history_input': False})
            self.assertEqual(rerun.json()['status'], 'failed')
            history = client.get(f"{route}/execution-history/{rerun.json()['run_id']}").json()
            self.assertFalse(history['replayAvailable'])
            self.assertNotIn('replay', history)

    def test_replay_budget_counts_utf8_bytes_and_stops_before_large_tail(self):
        class Unreadable(dict):
            def items(self):
                raise AssertionError('Oversized input was traversed after reaching the limit')
        with patch.object(execution_history, 'INPUT_LIMIT', 6):
            self.assertEqual(execution_history.retained_input('éé'), 'éé')
            self.assertIs(execution_history.retained_input('ééé'), execution_history._MISSING)
            self.assertIsNone(execution_history.replay_input([123456, Unreadable(a=1)], enabled=True))

    def test_run_and_debug_label_only_retained_events_and_report_latest_error(self):
        from types import SimpleNamespace
        model = project('orders', {'id':'main','name':'Main','kind':'starter'})
        events = [dict(taskId='main', activityId=str(i), kind='activity', durationMs=1,
                       level='ERROR' if i in (1, 8) else 'INFO', message=str(i)) for i in range(10)]
        events.insert(5, dict(taskId='internal', kind='activity', level='ERROR', message='private'))
        result = SimpleNamespace(run_id='run', status='failed', logs=events, started_at='', ended_at='')
        trace = SimpleNamespace(events=events, capture=True, sequence=13, started_at='')
        with isolated_history(), patch.object(execution_history, 'PATH_LIMIT', 3), \
                patch.object(execution_history, 'label_event', wraps=execution_history.label_event) as label:
            execution_history.save_run(model, model.tasks[0], 'local', result)
            execution_history.save_debug(dict(project=model, environment='local', id='debug', entryTaskId='main',
                                              listenerMode=False, status='failed', logs=events, trace=trace))
            self.assertEqual(label.call_count, 8)
            for mode, omitted in [('run',7), ('debug',9)]:
                saved = execution_history.get_execution('orders', mode)
                self.assertEqual(saved['failure']['activityId'], '8')
                self.assertEqual(saved['omitted'], omitted)
                self.assertEqual([event['activityId'] for event in saved['path']], ['7','8','9'])

    def test_retention_and_size_limits(self):
        with isolated_history(), \
                patch.object(execution_history, 'HISTORY_LIMIT', 2), patch.object(execution_history, 'PATH_LIMIT', 3):
            for execution_id in ('one', 'two', 'three'):
                execution_history.save('orders', {'id': execution_id}, [{'index': index} for index in range(5)], omitted=1)
            execution_history.close()
            self.assertEqual([row['id'] for row in execution_history.list_executions('orders')], ['three', 'two'])
            self.assertIsNone(execution_history.get_execution('orders', 'one'))
            retained = execution_history.get_execution('orders', 'three')
            self.assertEqual(retained['omitted'], 3)
            self.assertEqual(retained['path'], [{'index': 2}, {'index': 3}, {'index': 4}])
            self.assertIsNone(execution_history.replay_input('x' * execution_history.INPUT_LIMIT, enabled=True))
            self.assertEqual(execution_history.replay_input('<order/>', enabled=True, inputFormat='xml'),
                             {'input': '<order/>', 'inputFormat': 'xml'})
            execution_history.delete_project_history('orders')
            self.assertEqual(execution_history.list_executions('orders'), [])
