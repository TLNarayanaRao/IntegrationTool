import os, tempfile, unittest

os.environ.setdefault('MINA_DATA_DIR', tempfile.mkdtemp(prefix='mina-debug-replaced-'))

from fastapi.testclient import TestClient
from app.main import app


PROJECT = {'id': 'replaced-debug', 'name': 'Replaced debug', 'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'activities': [
    {'id': 'start', 'type': 'start', 'name': 'Start'},
    {'id': 'log', 'type': 'log', 'name': 'Log', 'config': {'message': '${input.marker}'}},
    {'id': 'end', 'type': 'end', 'name': 'End'}],
    'transitions': [{'id': 'to-log', 'source': 'start', 'target': 'log'}, {'id': 'to-end', 'source': 'log', 'target': 'end'}]}]}


class ReplacedDebugSessionTests(unittest.TestCase):
    def test_a_replaced_session_says_it_ended_instead_of_returning_empty_values(self):
        client = TestClient(app)
        self.assertEqual(client.put('/api/projects/replaced-debug', json=PROJECT).status_code, 200)
        first = client.post('/api/projects/replaced-debug/debug', json={'task_id': 'main', 'input': {'marker': 'A'}, 'breakpoints': ['log']}).json()
        action = f"/api/debug/{first['sessionId']}/action"
        paused = client.post(action, json={'action': 'continue'}).json()
        self.assertEqual(paused['currentActivityId'], 'log')
        self.assertEqual(client.post(action, json={'action': 'evaluate', 'expression': '${input.marker}'}).json()['lastEvaluation'],
                         {'expression': '${input.marker}', 'value': 'A'})
        # Studio keeps one Debug session per project: a new start replaces the paused one.
        second = client.post('/api/projects/replaced-debug/debug', json={'task_id': 'main', 'input': {'marker': 'B'}, 'pause_at_entry': True}).json()
        self.assertNotEqual(second['sessionId'], first['sessionId'])
        ended = client.post(action, json={'action': 'evaluate', 'expression': '${input.marker}'}).json()['lastEvaluation']
        self.assertNotIn('value', ended)
        self.assertIn('Start Debug again', ended['error'])
        skipped = client.post(action, json={'action': 'skip_activity'})
        self.assertGreaterEqual(skipped.status_code, 400)
        client.post(f"/api/debug/{second['sessionId']}/action", json={'action': 'stop'})


if __name__ == '__main__':
    unittest.main()
