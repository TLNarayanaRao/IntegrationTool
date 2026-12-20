"""Production hardening by default, guarded by the generated tests, plus the repair regression guard.

Offline only: OPENAI_API_KEY is empty, so no provider is ever contacted.
"""
import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import ai_autonomy, ai_developer
from app.main import app
from tests.test_ai_autonomy_ledger import run

OFFLINE = {'OPENAI_API_KEY': ''}
REST = 'Consume orders from the Kafka topic orders.in, parse JSON and POST them to https://erp.example.com/api/orders.'


def activities(project, kind=None):
    return [a for t in project['tasks'] for a in t['activities'] if kind is None or a['type'] == kind]


def property_row(project, env, key):
    return next(r for r in project['properties'][env] if r['key'] == key)


class HardeningTests(unittest.TestCase):
    def test_defaults_add_retries_logging_and_connection_properties_and_keep_tests_green(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = run(client, requirement=REST)
        result = view['result']
        report = result['report']
        self.assertEqual(result['status'], 'verified', report['remainingIssues'])
        steps = {h['step'] for h in report['hardening'] if not h.get('skipped')}
        self.assertEqual(steps, {'retries', 'correlationLogging', 'connectionProperties'})
        self.assertEqual([s['enabled'] for s in report['plan']['hardening']], [True, True, True])
        project = result['proposal']['project']
        rest = activities(project, 'rest') + activities(project, 'http')
        advanced = next(a['config']['advanced'] for a in rest if a['config'].get('advanced', {}).get('retryEnabled'))
        self.assertEqual(advanced['retryCount'], 3)
        self.assertEqual(advanced['retryBackoff'], 'exponential')
        # A write never retries on a timeout, which could deliver twice.
        self.assertNotIn('HTTP_TIMEOUT', advanced['retryFaultTypes'])
        self.assertIn('503', advanced['retryFaultTypes'])
        log = next(a for a in activities(project, 'log') if a['id'] == 'Log-Transaction')
        self.assertNotIn('${input.request', json.dumps(log['config']))  # the payload is never logged
        kafka = next(r for r in project['resources'] if r['type'] == 'kafka')
        self.assertRegex(kafka['config']['bootstrapServers'], r'^\$\{properties\.\w+\}$')
        self.assertTrue(any('KAFKA connection settings' in line for line in report['environmentSetup']))
        self.assertTrue(report['finalTests']['passed'] == report['finalTests']['total'] > 0)
        self.assertIn('Hardening', [d['name'] for d in report['quality']['dimensions']])

    def test_each_step_can_be_switched_off(self):
        off = {'retries': False, 'correlationLogging': False, 'connectionProperties': False}
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = run(client, requirement=REST, hardening=off)
        report = view['result']['report']
        self.assertEqual(report['hardening'], [])
        self.assertEqual([s['enabled'] for s in report['plan']['hardening']], [False, False, False])
        project = view['result']['proposal']['project']
        self.assertFalse(any(a['id'] == 'Log-Transaction' for a in activities(project)))
        self.assertFalse(any(a['config'].get('advanced', {}).get('retryEnabled') for a in activities(project)
                             if isinstance(a.get('config'), dict)))

    def test_secrets_are_empty_password_properties_in_every_environment(self):
        requirement = 'Every night at 2am read invoices from the Postgres table billing.invoices and post them to https://ledger.example.com/api/invoices.'
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = run(client, requirement=requirement)
        project = view['result']['proposal']['project']
        jdbc = next(r for r in project['resources'] if r['type'] == 'jdbc')
        self.assertEqual(jdbc['config']['driver'], 'postgresql')
        key = jdbc['config']['password'][len('${properties.'):-1]
        for env in ('local', 'dev', 'qa', 'pre', 'production'):
            row = property_row(project, env, key)
            self.assertEqual((row['data_type'], row['value']), ('password', ''))
        listed = {row['key']: row for row in view['result']['report']['properties']}
        self.assertEqual(listed[key]['dataType'], 'password')

    def test_a_step_that_breaks_a_passing_test_is_skipped_and_reported(self):
        real = ai_autonomy._logging_steps

        def breaking(owned, applied):
            real(owned, applied)
            for task in owned:  # simulate a logging change that breaks the Main flow
                for item in task['activities']:
                    if item['id'] == 'Log-Transaction':
                        item['type'] = 'throw'
                        item['config'] = {'operation': 'throw', 'faultType': 'BrokenByHardening', 'message': 'broken'}
        with patch.dict(os.environ, OFFLINE), patch.object(ai_autonomy, '_logging_steps', breaking), TestClient(app) as client:
            view = run(client, requirement=REST)
        report = view['result']['report']
        skipped = [h for h in report['hardening'] if h.get('skipped')]
        self.assertEqual([h['step'] for h in skipped], ['correlationLogging'])
        self.assertIn('skipped because it would break', skipped[0]['detail'])
        kept = {h['step'] for h in report['hardening'] if not h.get('skipped')}
        self.assertEqual(kept, {'retries', 'connectionProperties'})
        self.assertFalse(any(a['id'] == 'Log-Transaction' for a in activities(view['result']['proposal']['project'])))
        self.assertEqual(view['result']['status'], 'verified', report['remainingIssues'])


class RequestedRetryTests(unittest.TestCase):
    def test_generic_retry_phrases_are_read(self):
        got = ai_autonomy.requested_retry('Post each event to the CRM. Retry 4 times every 10 seconds on 503 and timeouts.')
        self.assertEqual(got, {'count': 4, 'seconds': 10, 'faults': ['timeout', '503'], 'backoff': 'fixed'})
        self.assertIsNone(ai_autonomy.requested_retry('Do not retry failed calls.'))
        self.assertEqual(ai_autonomy.requested_retry('retry twice with exponential backoff')['count'], 2)

    def test_retry_expectations_update_generated_fault_tests(self):
        suite = {'cases': [{'name': 'fault', 'mocks': [{'task': 't', 'activity': 'a', 'fault': {'type': 'HTTP', 'code': '503'}}],
                            'verify': [{'task': 't', 'activity': 'a', 'times': 1}]},
                           {'name': 'other fault', 'mocks': [{'task': 't', 'activity': 'a', 'fault': {'type': 'Bad', 'code': '400'}}],
                            'verify': [{'task': 't', 'activity': 'a', 'times': 1}]}]}
        changed = ai_autonomy._retry_expectations([suite], 't', 'a', {'retryCount': 3, 'retryFaultTypes': '429,503'})
        self.assertEqual(changed, 1)
        self.assertEqual(suite['cases'][0]['verify'][0]['times'], 4)
        self.assertTrue(suite['cases'][0]['simulateRetryDelays'])
        self.assertEqual(suite['cases'][1]['verify'][0]['times'], 1)


class RegressionGuardTests(unittest.TestCase):
    def test_a_repair_that_breaks_a_passing_test_is_rolled_back_and_explained(self):
        from tests.test_ai_developer import CLEAN, injecting, remove_source_topic
        real = ai_developer.deterministic_repairs
        calls = []

        def repairs(state, failures, requirement, tried):
            out = real(state, failures, requirement, tried)
            if not calls:
                # A "repair" that also changes a passing test's expectation.
                for case in state.project['test_suites']['AI Retry checks']['cases']:
                    case['expectedStatus'] = 'faulted' if case.get('expectedStatus', 'completed') == 'completed' else 'completed'
            calls.append(len(out))
            return out
        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', injecting(remove_source_topic)), \
                patch.object(ai_developer, 'deterministic_repairs', repairs), TestClient(app) as client:
            view = run(client, requirement=CLEAN)
        report = view['result']['report']
        first = report['iterations'][0]
        self.assertTrue(first['rolledBack'])
        self.assertTrue(all(r['strategy'] == 'rollback' and 'AI Retry checks' in r['change'] for r in first['rolledBack']))
        self.assertEqual(first['rolledBack'][0]['pattern'], 'Regression guard')
        events = [e for e in view['events'] if e['step'] == 'repair' and e['status'] == 'failed']
        self.assertTrue(any('was undone' in e['title'] for e in events))
        # The broken expectation never reaches the draft.
        cases = (view['result']['proposal'] or {}).get('project', {}).get('test_suites', {}).get('AI Retry checks', {}).get('cases', [])
        self.assertFalse(any(c.get('expectedStatus') == 'faulted' and 'fault' not in json.dumps(c.get('mocks')) for c in cases))

    def test_every_repair_explains_its_pattern(self):
        from tests.test_ai_developer import CLEAN, injecting, remove_source_topic
        with patch.dict(os.environ, OFFLINE), patch.object(ai_developer, 'build_design', injecting(remove_source_topic)), \
                TestClient(app) as client:
            view = run(client, requirement=CLEAN)
        repairs = [r for it in view['result']['report']['iterations'] for r in it['repairs']]
        self.assertTrue(repairs)
        for repair in repairs:
            self.assertTrue(repair['pattern'] and repair['why'], repair)


class ModelPathTests(unittest.TestCase):
    """With a key the model repairs what patterns cannot; it only ever sees redacted text (MockTransport)."""

    def test_model_repair_input_is_redacted_and_explained(self):
        import httpx
        from copy import deepcopy
        from tests.test_ai_developer import CLEAN, REAL_CLIENT, activity, injecting, model_reply
        calls, pristine = [], {}

        def defects(project):
            pristine.update(deepcopy(project))
            project['description'] = 'Owner note: password=hunter3-inline token: abcDEF123456'
            activity(project, 'Router', 'Call-Main')['config']['inputMappings']['request'] = '${activities.Ghost.output}'

        def handler(request):
            calls.append(request.content.decode())
            design = {k: pristine[k] for k in ('name', 'description', 'tasks', 'resources', 'schemas', 'packaging')}
            return model_reply(json.dumps({'summary': 'Repaired', 'project': design}))
        factory = lambda **options: REAL_CLIENT(transport=httpx.MockTransport(handler), **options)
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-fixture-NOT-A-SECRET'}), \
                patch.object(ai_developer, 'build_design', injecting(defects)), \
                patch('app.ai_developer.httpx.AsyncClient', side_effect=factory), TestClient(app) as client:
            view = run(client, requirement=CLEAN)
        self.assertEqual(len(calls), 1)
        self.assertNotIn('hunter3-inline', calls[0])
        self.assertNotIn('sk-fixture', json.dumps(view))
        model = [r for it in view['result']['report']['iterations'] for r in it['repairs'] if r['strategy'] == 'model']
        self.assertEqual(model[0]['pattern'], 'Model repair')


if __name__ == '__main__':
    unittest.main()
