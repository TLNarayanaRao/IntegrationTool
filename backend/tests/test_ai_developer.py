"""Autonomous AI developer: plan → build → verify → repair → deliver, proved offline through the API.

The model provider is never contacted: every provider call goes to httpx.MockTransport.
"""
import asyncio
import json
import os
import threading
import time
import unittest
from copy import deepcopy
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import ai_developer, ai_understanding_build
from app.ai_build_service import build_design as real_build_design
from app.main import app
from app.models import AIBuildRequest

CLEAN = ('Receive orders from Kafka topic orders.in. Parse JSON. Send to GCP Pub/Sub topic orders.out. '
         'Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff.')
LISTENER = 'Host POST /orders using an HTTP Listener. Parse JSON. Send response.'
REAL_CLIENT = httpx.AsyncClient
TERMINAL = ('completed', 'failed', 'cancelled')
OFFLINE = {'OPENAI_API_KEY': ''}


def wait_for(client, job_id, *, statuses=TERMINAL, timeout=60, predicate=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = client.get(f'/api/ai/develop/{job_id}')
        assert view.status_code == 200, view.text
        body = view.json()
        if body['status'] in statuses or (predicate and predicate(body)):
            return body
        time.sleep(0.02)
    raise AssertionError(f'job {job_id} did not finish: {body}')


def develop(client, **body):
    response = client.post('/api/ai/develop', json={'requirement': CLEAN, **body})
    assert response.status_code == 202, response.text
    return wait_for(client, response.json()['jobId'])


def activity(project, task_name, activity_id):
    task = next(t for t in project['tasks'] if t['name'] == task_name)
    return next(a for a in task['activities'] if a['id'] == activity_id)


def injecting(mutate):
    """Wrap the real offline build and change its design before the loop sees it."""
    async def build(request, **options):
        with patch.dict(os.environ, OFFLINE):
            proposal = await real_build_design(request, **options)
        mutate(proposal['project'])
        return proposal
    return build


def remove_source_topic(project):
    activity(project, 'Router', 'Kafka-Receive-Message')['config'].pop('topic')


class CleanRequirementTests(unittest.TestCase):
    def test_kafka_transform_pubsub_with_retries_is_verified_in_one_iteration(self):
        started = time.perf_counter()
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = develop(client)
        elapsed = time.perf_counter() - started
        self.assertEqual(view['status'], 'completed', view)
        result = view['result']
        report = result['report']
        self.assertEqual(result['status'], 'verified', report['remainingIssues'])
        self.assertTrue(result['draft'])
        self.assertEqual(len(report['iterations']), 1)
        self.assertEqual(report['stopReason'], 'green')
        tests = report['finalTests']
        self.assertGreater(tests['total'], 20)
        self.assertEqual(tests['passed'], tests['total'])
        self.assertEqual(tests['modes'], ['Run', 'Debug'])
        self.assertIn('AI Retry checks', [suite['suite'] for suite in tests['suites']])
        self.assertTrue(all(row['status'] == 'completed' for row in report['smoke']), report['smoke'])
        # Plan, assumptions and timeline are explicit.
        self.assertIn('Pub/Sub Publisher', report['plan']['destinations'])
        self.assertTrue(report['assumptions'])
        steps = [event['step'] for event in view['events']]
        for step in ('plan', 'build', 'verify', 'deliver'):
            self.assertIn(step, steps)
        # Connections need environment settings. They are setup, not defects.
        self.assertTrue(any('KAFKA connection settings' in line for line in report['environmentSetup']))
        proposal = result['proposal']
        self.assertEqual(proposal['scope'], 'project')
        self.assertEqual(proposal['project']['packaging']['environment'], 'dev')
        self.assertIn('AI Resilience Lab', proposal['project']['test_suites'])
        self.assertLess(report['timings']['totalMs'], 15000)
        self.assertLess(elapsed, 20)
        print(f'\n[timing] clean run: {report["timings"]} wall {elapsed:.2f}s, {tests["total"]} Run/Debug cases')


class RepairTests(unittest.TestCase):
    def test_injected_defects_are_detected_and_repaired_in_a_later_iteration(self):
        def defects(project):
            remove_source_topic(project)
            call = activity(project, 'Router', 'Call-Main')['config']['inputMappings']
            call['request'] = '${activities.Parse-JSn.output}'
            publisher = activity(project, 'Publication', 'Pub-Sub-Publisher')['config']['advanced']
            publisher['retryFaultTypes'] = 'Timeout,429,503'
            # A Studio-required input left unbound.
            transform = next(t for t in project['tasks'] if t['name'] == 'Transformation')
            transform['activities'].insert(1, {'id': 'Map-Order', 'name': 'Map-Order', 'type': 'mapper',
                                               'position': {'x': 200, 'y': 100},
                                               'config': {'operation': 'map', 'mappings': [
                                                   {'target': 'document', 'source': '${last}'}],
                                                   'targetSchema': {'type': 'object', 'properties': {
                                                       'document': {'type': 'object', 'additionalProperties': True}}}}})
            edge = transform['transitions'][0]
            transform['transitions'] = [{**edge, 'target': 'Map-Order', 'id': 'e1'},
                                        {**edge, 'source': 'Map-Order', 'id': 'e2'}]

        started = time.perf_counter()
        # The build binds an unset Transform source itself; leave it unset for the repair loop.
        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', injecting(defects)), \
                patch.object(ai_understanding_build, '_bind_transform_sources'), TestClient(app) as client:
            view = develop(client)
        elapsed = time.perf_counter() - started
        result = view['result']
        report = result['report']
        first, last = report['iterations'][0], report['iterations'][-1]
        kinds = {(f['kind'], f['field']) for f in first['failures']}
        self.assertIn(('missing-field', 'topic'), kinds)
        self.assertIn(('reference', 'inputMappings.request'), kinds)
        self.assertIn(('fault-name', 'advanced.retryFaultTypes'), kinds)
        self.assertIn(('missing-field', 'source'), kinds)
        failure = next(f for f in first['failures'] if f['kind'] == 'reference')
        self.assertEqual((failure['expected'], failure['actual']), ('Parse-JSON', 'Parse-JSn'))
        self.assertEqual({r['strategy'] for r in first['repairs']},
                         {'requirement-setting', 'rename-reference', 'replace-fault', 'bind-document'})
        self.assertEqual(len(report['iterations']), 2)
        self.assertEqual(last['failures'], [])
        self.assertEqual(result['status'], 'verified', report['remainingIssues'])
        project = result['proposal']['project']
        self.assertEqual(activity(project, 'Router', 'Kafka-Receive-Message')['config']['topic'], 'orders.in')
        self.assertEqual(activity(project, 'Router', 'Call-Main')['config']['inputMappings']['request'],
                         '${activities.Parse-JSON.output}')
        self.assertEqual(activity(project, 'Publication', 'Pub-Sub-Publisher')['config']['advanced']['retryFaultTypes'],
                         'TimeoutError,429,503')
        repairs = [event for event in view['events'] if event['step'] == 'repair' and event['status'] == 'completed']
        self.assertEqual(len(repairs), 1)
        print(f'\n[timing] repaired run: {report["timings"]} wall {elapsed:.2f}s')

    def test_missing_error_handler_and_connection_are_added(self):
        def defects(project):
            router = next(t for t in project['tasks'] if t['name'] == 'Router')
            router['activities'] = [a for a in router['activities'] if a['type'] not in ('catch', 'rethrow')]
            router['transitions'] = [e for e in router['transitions'] if e['source'] != 'Catch-Router-Fault']
            # Suites generated for the removed handler cannot apply to a design without it.
            for name in ('AI Failure checks', 'AI Resilience Lab', 'AI Retry checks'):
                project['test_suites'].pop(name, None)
            activity(project, 'Publication', 'Pub-Sub-Publisher')['config'].pop('resourceId')

        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', injecting(defects)), \
                TestClient(app) as client:
            view = develop(client)
        report = view['result']['report']
        kinds = {f['kind'] for f in report['iterations'][0]['failures']}
        self.assertTrue({'missing-error-handler', 'missing-connection'} <= kinds, kinds)
        project = view['result']['proposal']['project']
        router = next(t for t in project['tasks'] if t['name'] == 'Router')
        self.assertIn('catch', [a['type'] for a in router['activities']])
        self.assertTrue(activity(project, 'Publication', 'Pub-Sub-Publisher')['config']['resourceId'])
        self.assertEqual(view['result']['status'], 'verified', report['remainingIssues'])

    def test_unrepairable_failure_stops_on_no_progress_with_an_honest_report(self):
        def defects(project):
            remove_source_topic(project)
            suite = project['test_suites']['AI Router checks']
            impossible = deepcopy(suite['cases'][0])
            impossible.update(name='Impossible expectation', expected={'impossible': True})
            for key in ('verifyOrder', 'verify', 'assertions'):
                impossible.pop(key, None)
            suite['cases'].append(impossible)

        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', injecting(defects)), \
                TestClient(app) as client:
            view = develop(client, max_iterations=5)
        result = view['result']
        report = result['report']
        self.assertEqual(result['status'], 'partially verified')
        self.assertEqual(report['stopReason'], 'no-progress')
        self.assertEqual(len(report['iterations']), 2)
        self.assertEqual(report['iterations'][0]['repairs'][0]['strategy'], 'requirement-setting')
        self.assertEqual({f['kind'] for f in report['iterations'][1]['failures']}, {'test'})
        self.assertEqual(report['iterations'][1]['repairs'], [])
        self.assertTrue(any('Impossible expectation' in line and 'Run, Debug' in line for line in report['remainingIssues']),
                        report['remainingIssues'])
        self.assertEqual(report['finalTests']['failed'], 2)
        self.assertEqual(result['proposal']['verification']['status'], 'partial')
        self.assertTrue(any(event['status'] == 'skipped' and event['step'] == 'repair' for event in view['events']))

    def test_iteration_budget_is_respected(self):
        def defects(project):
            remove_source_topic(project)
            activity(project, 'Publication', 'Pub-Sub-Publisher')['config']['advanced']['retryFaultTypes'] = 'Timeout'
        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', injecting(defects)), \
                TestClient(app) as client:
            view = develop(client, max_iterations=1)
        report = view['result']['report']
        self.assertEqual(len(report['iterations']), 1)
        self.assertEqual(report['stopReason'], 'iteration-budget')
        self.assertEqual(view['result']['status'], 'partially verified')


class ImproveTests(unittest.TestCase):
    def base_project(self):
        with patch.dict(os.environ, OFFLINE):
            proposal = asyncio.run(real_build_design(AIBuildRequest(scope='task', requirement=LISTENER)))
        project = deepcopy(proposal['project'])
        task = project['tasks'][0]
        task.update(id='orders-api', name='Orders-API')
        ids = {a['type']: a['id'] for a in task['activities']}
        project.update(id='improve-me', name='Improve-Me')
        project['properties'] = {'local': [{'key': 'db.password', 'value': 'hunter2-property', 'data_type': 'password'}]}
        project['resources'] = [{**r, 'config': {**r.get('config', {}), 'password': '${properties.db.password}'}}
                                for r in project['resources']]
        project['test_suites'] = {'Orders regression': {'cases': [{
            'name': 'Parses each order once', 'task': 'orders-api', 'input': {},
            'mocks': [{'task': 'orders-api', 'activity': ids['http_listener'], 'output': {'body': '{"id": 1}'}},
                      {'task': 'orders-api', 'activity': ids['json'], 'output': {'id': 1}},
                      {'task': 'orders-api', 'activity': ids['http_response'], 'output': {'status': 200}}],
            'verify': [{'task': 'orders-api', 'activity': ids['json'], 'times': 1}]}]}}
        return project

    def test_improve_mode_detects_a_regression_in_an_existing_suite(self):
        base = self.base_project()
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = develop(client, mode='improve', change='replace_task', target_task_id='orders-api', project=base,
                           requirement='Host POST /orders using an HTTP Listener. Parse XML. Send response.')
        text = json.dumps(view)
        self.assertNotIn('hunter2-property', text)
        result = view['result']
        report = result['report']
        self.assertEqual(report['baselineTests']['passed'], 2)
        self.assertEqual(result['status'], 'partially verified')
        self.assertEqual({(r['suite'], r['mode']) for r in report['regressions']},
                         {('Orders regression', 'Run'), ('Orders regression', 'Debug')})
        self.assertIn('regression', {f['kind'] for f in report['iterations'][-1]['failures']})
        changed = report['changeSummary']['tasksChanged']
        self.assertEqual(changed[0]['task'], 'Orders-API')
        self.assertTrue(any('Parse' in name for name in changed[0]['activitiesRemoved']), changed)
        self.assertTrue(report['changeSummary']['lines'])
        # The draft replaces only the selected task and keeps its identity.
        proposal = result['proposal']
        self.assertEqual(proposal['scope'], 'task')
        self.assertEqual([t['id'] for t in proposal['project']['tasks']], ['orders-api'])
        self.assertNotIn('properties', proposal['project'])

    def test_improve_mode_appends_tasks_without_regressions(self):
        base = self.base_project()
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = develop(client, mode='improve', change='append', project=base)
        result = view['result']
        report = result['report']
        self.assertEqual(report['regressions'], [])
        self.assertEqual(result['status'], 'verified', report['remainingIssues'])
        added = {row['task'] for row in report['changeSummary']['tasksAdded']}
        self.assertIn('Router', added)
        self.assertNotIn('Orders-API', [t['name'] for t in result['proposal']['project']['tasks']])
        suites = {s['suite'] for s in report['finalTests']['suites']}
        self.assertIn('Orders regression', suites)
        self.assertNotIn('Orders regression', result['proposal']['project'].get('test_suites', {}))
        self.assertNotIn('hunter2-property', json.dumps(view))


class BlockingBuild:
    """A build that waits until the test releases it, to observe a running job."""

    def __init__(self):
        self.release, self.entered = threading.Event(), threading.Event()

    async def __call__(self, request, **options):
        self.entered.set()
        await asyncio.to_thread(self.release.wait, 30)
        with patch.dict(os.environ, OFFLINE):
            return await real_build_design(request, **options)


class JobControlTests(unittest.TestCase):
    def test_cancel_mid_run(self):
        build = BlockingBuild()
        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', build), TestClient(app) as client:
            job = client.post('/api/ai/develop', json={'requirement': CLEAN}).json()['jobId']
            self.assertTrue(build.entered.wait(10))
            running = client.get(f'/api/ai/develop/{job}').json()
            self.assertEqual((running['status'], running['step']), ('running', 'build'))
            started = time.perf_counter()
            stop = client.post(f'/api/ai/develop/{job}/cancel')
            self.assertEqual(stop.json()['status'], 'cancelling')
            view = wait_for(client, job, timeout=5)
            self.assertLess(time.perf_counter() - started, 2)
            build.release.set()
        self.assertEqual(view['status'], 'cancelled')
        self.assertNotIn('result', view)
        self.assertEqual(view['events'][-1]['status'], 'cancelled')

    def test_concurrency_limit_and_bounded_retention(self):
        jobs = ai_developer.developer_jobs
        build = BlockingBuild()
        with patch.dict(os.environ, OFFLINE), patch.object(jobs, 'max_active', 2), patch.object(jobs, 'max_finished', 2), \
                patch.object(ai_developer, 'build_design', build), TestClient(app) as client:
            first = client.post('/api/ai/develop', json={'requirement': CLEAN}).json()['jobId']
            second = client.post('/api/ai/develop', json={'requirement': CLEAN}).json()['jobId']
            refused = client.post('/api/ai/develop', json={'requirement': CLEAN})
            self.assertEqual(refused.status_code, 429, refused.text)
            for job in (first, second):
                client.post(f'/api/ai/develop/{job}/cancel')
                wait_for(client, job)
            build.release.set()
            # Finished runs are retained up to the bound; older ones expire.
            finished = [develop(client, requirement='Please do something useful with the data.')['jobId'] for _ in range(3)]
            self.assertLessEqual(len(jobs.jobs), 2)
            self.assertEqual(client.get(f'/api/ai/develop/{finished[0]}').status_code, 404)
            self.assertEqual(client.get(f'/api/ai/develop/{finished[-1]}').status_code, 200)
            self.assertEqual(client.get('/api/ai/develop/unknown-job').status_code, 404)
            self.assertEqual(client.post('/api/ai/develop/unknown-job/cancel').status_code, 404)
            with patch.object(jobs, 'finished_ttl', 0):
                time.sleep(0.01)
                self.assertEqual(client.get(f'/api/ai/develop/{finished[-1]}').status_code, 404)
            # Incremental polling returns only new events.
            view = develop(client, requirement='Please do something useful with the data.')
            later = client.get(f'/api/ai/develop/{view["jobId"]}?since={view["lastSeq"]}').json()
            self.assertEqual(later['events'], [])

    def test_parallel_runs_verify_independently_without_blocking_the_api(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            jobs = [client.post('/api/ai/develop', json={'requirement': requirement}).json()['jobId']
                    for requirement in (CLEAN, LISTENER)]
            started = time.perf_counter()
            health = client.get('/api/health')
            self.assertEqual(health.status_code, 200)
            self.assertLess(time.perf_counter() - started, 1)
            views = [wait_for(client, job) for job in jobs]
        self.assertEqual([view['result']['status'] for view in views], ['verified', 'verified'])
        self.assertEqual([len(view['result']['report']['iterations']) for view in views], [1, 1])

    def test_request_validation(self):
        with TestClient(app) as client:
            for body in ({'requirement': 'short'}, {'requirement': CLEAN, 'max_iterations': 9},
                         {'requirement': CLEAN, 'time_limit_seconds': 1}, {'requirement': CLEAN, 'mode': 'deploy'}):
                self.assertEqual(client.post('/api/ai/develop', json=body).status_code, 422)

    def test_blocking_ambiguity_needs_input(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = develop(client, requirement='Please do something useful with the data.')
            contradictory = develop(client, requirement=CLEAN + ' On error log and rethrow. On error log and return a fallback.')
        self.assertEqual(view['result']['status'], 'needs input')
        self.assertIsNone(view['result']['proposal'])
        self.assertTrue(view['result']['report']['questions']['blocking'])
        self.assertEqual(contradictory['result']['status'], 'needs input')
        self.assertIn('Choose one Router error outcome', contradictory['result']['report']['remainingIssues'][0])


def model_reply(text, status='completed'):
    return httpx.Response(200, json={'status': status, 'output': [{'content': [{'type': 'output_text', 'text': text}]}]})


class ModelRepairTests(unittest.TestCase):
    """The model repair round sends the failing design and its structured failures."""

    GHOST = '${activities.Ghost-Step.output}'

    def run_with_provider(self, handler):
        calls = []

        def transport(request):
            calls.append(json.loads(request.content))
            return handler(request)

        pristine = {}

        def defects(project):
            pristine.update(deepcopy(project))
            activity(project, 'Router', 'Call-Main')['config']['inputMappings']['request'] = self.GHOST
            activity(project, 'Router', 'Kafka-Receive-Message')['config']['password'] = 'hunter2-literal'

        factory = lambda **options: REAL_CLIENT(transport=httpx.MockTransport(transport), **options)
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-fixture-NOT-A-SECRET'}), \
                patch.object(ai_developer, 'build_design', injecting(defects)), \
                patch('app.ai_developer.httpx.AsyncClient', side_effect=factory), TestClient(app) as client:
            self.pristine = pristine
            view = develop(client)
        return view, calls

    def test_model_repair_round_fixes_what_deterministic_repairs_cannot(self):
        def handler(request):
            design = {k: self.pristine[k] for k in ('name', 'description', 'tasks', 'resources', 'schemas', 'packaging')}
            return model_reply(json.dumps({'summary': 'Repaired', 'project': design}))

        view, calls = self.run_with_provider(handler)
        result = view['result']
        report = result['report']
        self.assertEqual(len(calls), 1)
        sent = calls[0]
        payload = json.loads(sent['input'])
        self.assertIn('Ghost-Step', json.dumps(payload['failures']))
        self.assertNotIn('hunter2-literal', json.dumps(sent))
        self.assertNotIn('test_suites', payload['design'])
        first = report['iterations'][0]
        self.assertIn('model', {r['strategy'] for r in first['repairs']})
        self.assertIn('clear-secret', {r['strategy'] for r in first['repairs']})
        self.assertEqual(result['status'], 'verified', report['remainingIssues'])
        self.assertEqual(activity(result['proposal']['project'], 'Router', 'Call-Main')['config']['inputMappings']['request'],
                         '${activities.Parse-JSON.output}')
        self.assertNotIn('sk-fixture', json.dumps(view))
        self.assertNotIn('hunter2-literal', json.dumps(view))

    def test_malformed_or_unsafe_model_output_is_rejected_and_reported(self):
        def credential_reply(request):
            design = deepcopy({k: self.pristine[k] for k in ('name', 'description', 'tasks', 'resources', 'schemas', 'packaging')})
            activity(design, 'Router', 'Kafka-Receive-Message')['config']['password'] = 'model-invented-secret'
            return model_reply(json.dumps({'summary': 'x', 'project': design}))

        cases = {
            'not json': lambda request: model_reply('this is not a design'),
            'no project': lambda request: model_reply(json.dumps({'summary': 'nothing'})),
            'nested': lambda request: model_reply('[' * 200000),
            'incomplete': lambda request: model_reply('{}', status='incomplete'),
            'envelope': lambda request: httpx.Response(200, text='<html>gateway</html>'),
            'server error': lambda request: httpx.Response(503, text='busy'),
            'credential': credential_reply,
        }
        for name, handler in cases.items():
            with self.subTest(name):
                view, calls = self.run_with_provider(handler)
                self.assertEqual(view['status'], 'completed', view)
                result = view['result']
                report = result['report']
                self.assertEqual(len(calls), 1)
                self.assertEqual(result['status'], 'partially verified')
                self.assertEqual(report['stopReason'], 'no-progress')
                self.assertTrue(report['iterations'][0].get('modelRepair'), report['iterations'][0])
                self.assertTrue(any('Ghost-Step' in line for line in report['remainingIssues']))
                self.assertNotIn('model-invented-secret', json.dumps(view))
                self.assertNotIn('sk-fixture', json.dumps(view))


class CredentialTests(unittest.TestCase):
    def test_credentials_in_the_requirement_stop_before_any_work_and_are_never_echoed(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = develop(client, requirement=CLEAN + ' Kafka password=hunter2-secret')
        self.assertEqual(view['result']['status'], 'needs input')
        self.assertNotIn('hunter2-secret', json.dumps(view))
        self.assertIn('Leave credentials out', view['result']['report']['remainingIssues'][0])

    def test_literal_credentials_and_url_userinfo_are_removed_from_the_draft(self):
        def defects(project):
            activity(project, 'Router', 'Kafka-Receive-Message')['config']['saslPassword'] = 'hunter2-literal'
            activity(project, 'Publication', 'Pub-Sub-Publisher')['config']['endpoint'] = 'https://svc:hunter2-url@pubsub.example.test'

        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', injecting(defects)), \
                TestClient(app) as client:
            view = develop(client)
        text = json.dumps(view)
        self.assertNotIn('hunter2-literal', text)
        self.assertNotIn('hunter2-url', text)
        report = view['result']['report']
        self.assertEqual({f['kind'] for f in report['iterations'][0]['failures']}, {'credential'})
        self.assertEqual(activity(view['result']['proposal']['project'], 'Publication', 'Pub-Sub-Publisher')['config']['endpoint'],
                         'https://pubsub.example.test')
        self.assertEqual(view['result']['status'], 'verified', report['remainingIssues'])


if __name__ == '__main__':
    unittest.main()
