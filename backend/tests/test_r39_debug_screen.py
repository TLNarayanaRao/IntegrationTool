"""What the Debug screen shows: details of every step, masked, and the endpoints of all running tasks."""
import asyncio
import json
import time
import unittest
from unittest.mock import patch

from app import main
from app.debug_details import MASK, MAX_ENTRIES, attach, preview, secret_values
from app.debugger import DebugManager
from app.models import Project
from app.runtime import WorkflowRuntime


def project(activities, transitions, properties=()):
    return Project.model_validate({
        'id': 'r39-debug', 'name': 'R39', 'active_environment': 'local', 'properties': {'local': list(properties)},
        'tasks': [{'id': 't', 'name': 'Orders', 'kind': 'subtask',
                   'activities': [{'id': key, 'type': kind, 'name': name, 'position': {'x': 0, 'y': 0}, 'config': config}
                                  for key, kind, name, config in activities],
                   'transitions': [{'id': f'{edge[0]}-{edge[1]}', 'source': edge[0], 'target': edge[1], **(edge[2] if len(edge) > 2 else {})}
                                   for edge in transitions]}]})


def debug(item, given):
    async def go():
        manager = DebugManager(WorkflowRuntime())
        session = manager.start(item, 't', given, {}, {value.key: value.value for value in item.properties['local']}, [])['sessionId']
        await manager.action(session, 'continue')
        return manager, manager.sessions[session]
    return asyncio.run(go())


class DetailedLogs(unittest.TestCase):
    def flow(self, source='${input.order.id}'):
        return project([('s', 'start', 'Start', {}), ('v', 'basic', 'Keep ID', {'operation': 'assign', 'variable': 'orderId', 'inputMappings': {'value': source}}),
                        ('b', 'log', 'Big', {'message': 'big'}), ('e', 'end', 'End', {})],
                       [('s', 'v'), ('v', 'b', {'type': 'success_condition', 'condition': '${input.order.id} > 100'}),
                        ('v', 'e', {'type': 'success_no_match'}), ('b', 'e')])

    def test_every_step_shows_its_data_and_the_path(self):
        _, state = debug(self.flow(), {'order': {'id': 7}})
        self.assertEqual(state['status'], 'completed')
        done = next(entry for entry in state['logs'] if entry['message'].startswith('Activity completed: Orders / Keep ID'))
        self.assertEqual(done['details']['input'], {'value': 7})
        self.assertEqual(done['details']['configuration']['variable'], 'orderId')
        self.assertEqual(done['details']['variables'], {'orderId': 7})
        self.assertIn('output', done['details'])
        path = next(entry for entry in state['logs'] if entry['message'].startswith('Transition: Keep ID'))
        self.assertEqual((path['level'], path['kind'], path['activityId']), ('DEBUG', 'transition', 'v'))
        self.assertIn('End (no matching condition). Not taken: Big (condition: ${input.order.id} > 100)', path['message'])
        self.assertIn('output', next(entry for entry in state['logs'] if entry['message'].startswith('Debug job completed'))['details'])

    def test_a_failed_step_shows_its_input_and_error(self):
        item = project([('s', 'start', 'Start', {}), ('x', 'json', 'Parse', {'operation': 'parse', 'schemaType': 'Native JSON', 'inputMappings': {'jsonString': '${input.text}'}}),
                        ('e', 'end', 'End', {})], [('s', 'x'), ('x', 'e')])

        async def go():
            manager = DebugManager(WorkflowRuntime())
            session = manager.start(item, 't', {'text': '{broken'}, {}, {}, [])['sessionId']
            try:
                await manager.action(session, 'continue')
            except Exception:
                pass
            return manager.sessions[session]
        state = asyncio.run(go())
        failed = next(entry for entry in state['logs'] if entry['message'].startswith('Activity failed: Orders / Parse'))
        self.assertEqual(failed['details']['input'], {'jsonString': '{broken'})
        self.assertTrue(failed['details']['error']['type'])
        self.assertTrue(failed['details']['error']['message'])

    def test_secrets_are_masked(self):
        item = project([('s', 'start', 'Start', {}), ('v', 'basic', 'Keep', {'operation': 'assign', 'variable': 'x', 'inputMappings': {'value': '${properties.db.password}'}}), ('e', 'end', 'End', {})],
                       [('s', 'v'), ('v', 'e')], [{'key': 'db.password', 'value': 'fixture-value-1', 'data_type': 'password'}])
        _, state = debug(item, {'headers': {'Authorization': 'Bearer abc', 'continuationToken': 'page2'}, 'apiKey': 'k-1', 'userId': 'u1'})
        text = json.dumps([entry.get('details') for entry in state['logs']])
        for hidden in ('fixture-value-1', 'Bearer abc', 'k-1'):
            self.assertNotIn(hidden, text)
        self.assertIn('u1', text)
        self.assertIn('page2', text)
        self.assertEqual(secret_values(item, 'local'), ['fixture-value-1'])
        self.assertEqual(preview({'password': '${properties.db.password}', 'token': ''}), {'password': '${properties.db.password}', 'token': ''})
        self.assertEqual(preview({'a': 'x' + 's3cr' * 200}, ['s3cr'])['a'].count('s3cr'), 0)

    def test_secrets_inside_pairs_and_text_are_masked(self):
        given = {'headerPairs': [{'name': 'Authorization', 'value': 'Bearer hidden1'}, {'name': 'Accept', 'value': 'text/plain'}],
                 'url': 'amqp://user:hidden2@host/q', 'raw': '{"id": 7, "password": "hidden3 x", "name": "Ann"}',
                 'escaped': '{\\"password\\": \\"hidden4\\"}', 'xml': '<a><ns:password>hidden5</ns:password><b>kept</b></a>',
                 'form': 'user=ann&client_secret=hidden6&page=2', 'sql': 'Server=s;Password=hidden7;Database=d',
                 'header': 'Basic aGlkZGVuOA==', 'reference': 'password=${properties.db.password}'}
        text = json.dumps(preview(given))
        self.assertNotIn('hidden', text)
        self.assertNotIn('aGlkZGVuOA', text)
        for kept in ('text/plain', 'Ann', '<b>kept</b>', 'page=2', 'Database=d', 'user=ann', '@host/q', '${properties.db.password}'):
            self.assertIn(kept, text)
        plain = 'The secretary reset the order; tokens: 5. Basic checks passed: yes'
        self.assertEqual(preview(plain), plain)

    def test_masking_a_long_text_is_quick(self):
        began = time.perf_counter()
        for text in ('password' * 90, 'a.' * 350, '<password ' * 70, '://' * 230, 'x:' * 350):
            preview([text] * 20)
        self.assertLess(time.perf_counter() - began, 2)

    def test_large_and_odd_values_stay_small(self):
        value = {'rows': [{'id': index, 'text': 'x' * 2000} for index in range(50000)], 'file': b'123', 'bad': float('nan')}
        shown = preview(value)
        self.assertLess(len(json.dumps(shown, allow_nan=False)), 8000)
        self.assertEqual(preview(b'123'), '(3 bytes)')
        self.assertEqual(preview([1] * 25)[-1], '… 5 more items')
        loop = []
        loop.append(loop)
        json.dumps(preview(loop))
        self.assertEqual(preview('short'), 'short')

    def test_only_the_latest_entries_keep_details(self):
        state = {'project': self.flow(), 'logs': []}
        for index in range(MAX_ENTRIES + 5):
            state['logs'].append({'message': str(index)})
            attach(state, output=index)
        self.assertIsNone(state['logs'][4]['details'])
        self.assertEqual(state['logs'][5]['details'], {'output': 5})

    def test_details_do_not_go_to_the_log_file(self):
        _, state = debug(self.flow(), {'order': {'id': 7}})
        written = []

        async def write(_project, _environment, entries):
            written.extend(entries)
        state['historyRecorded'] = True
        with patch.object(main, '_write_runtime_logs', write):
            asyncio.run(main._persist_debug_logs(state))
        self.assertEqual(len(written), len(state['logs']))
        self.assertFalse(any('details' in entry for entry in written))
        self.assertTrue(any('details' in entry for entry in state['logs']))


class HostedEndpoints(unittest.TestCase):
    def view(self, statuses, selected):
        tasks = {f't{index}': {'key': f'k{index}', 'name': f'Task {index}', 'packagePath': '', 'status': status, 'subtask': False}
                 for index, status in enumerate(statuses)}
        states = {f'k{index}': {'logs': [], 'endpoints': [{'taskId': f't{index}', 'activityId': 'in', 'url': f'http://localhost/{index}'}]} for index in range(len(statuses))}
        batch = {'id': 'b', 'mode': 'run', 'tasks': tasks, 'listeners': {}}
        with patch.dict(main.runtime_states, states), patch.object(main, '_batch_task_status', lambda row: row['status']):
            return main._batch_view('p', batch, selected)

    def test_all_running_tasks_are_listed_whichever_is_selected(self):
        for selected in ('t0', 't2', None):
            view = self.view(['listening', 'listening', 'listening'], selected)
            self.assertEqual([item['url'] for item in view['endpoints']], [f'http://localhost/{index}' for index in range(3)])
        self.assertEqual(view['endpoints'][1]['taskName'], 'Task 1')
        self.assertEqual(view['endpoints'][1]['taskStatus'], 'listening')

    def test_a_stopped_task_hosts_nothing(self):
        view = self.view(['listening', 'failed', 'completed'], 't1')
        self.assertEqual([item['taskId'] for item in view['endpoints']], ['t0'])


class ActiveExecution(unittest.TestCase):
    """A browser refresh must not leave endpoints hosted without a way to see or stop them."""
    def found(self):
        return asyncio.run(main.active_execution('p'))

    def test_nothing_is_running(self):
        with patch.dict(main.execution_batches, {}, clear=True), patch.dict(main.debugger.sessions, {}, clear=True), patch.dict(main.runtime_states, {}, clear=True):
            self.assertEqual(self.found(), {})

    def test_a_running_batch_is_found_and_a_finished_one_is_not(self):
        row = {'key': 'k', 'name': 'T', 'packagePath': '', 'status': 'running', 'subtask': False}
        batch = {'id': 'b', 'mode': 'run', 'tasks': {'t': row}, 'listeners': {}}
        with patch.dict(main.execution_batches, {'p': batch}, clear=True), patch.dict(main.debugger.sessions, {}, clear=True), patch.dict(main.runtime_states, {}, clear=True):
            self.assertEqual(self.found()['batch']['id'], 'b')
            row['status'] = 'completed'
            self.assertEqual(self.found(), {})

    def test_an_open_debug_session_is_found(self):
        item = project([('s', 'start', 'Start', {}), ('e', 'end', 'End', {})], [('s', 'e')])
        session = main.debugger.start(item, 't', {}, {}, {}, [])['sessionId']
        try:
            self.assertEqual(asyncio.run(main.active_execution('r39-debug'))['debug']['sessionId'], session)
            self.assertEqual(asyncio.run(main.active_execution('another')), {})
        finally:
            main.debugger.sessions.pop(session, None)


if __name__ == '__main__':
    unittest.main()
