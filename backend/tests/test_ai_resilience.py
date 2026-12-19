import asyncio
import os
import unittest
from unittest.mock import patch

from app.ai_build_service import AIBuildRequest, build_design
from app.ai_build_stages import retry_options
from app.ai_resilience import exception_path, retry_profile
from app.models import Project
from app.mypyunit import check_case, run_case, validate_suite
from app.retry_policy import RetryPlan


class ResilienceTests(unittest.TestCase):
    def test_retry_property_defaults_and_fallback(self):
        requirement = ('Receive orders from Kafka topic orders.in. Parse JSON. Send to GCP Pub/Sub topic orders.out. '
                       'Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff. '
                       'Use retry properties. Limit retry time to 50 seconds. On error log and return a fallback.')
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            design = asyncio.run(build_design(AIBuildRequest(requirement=requirement, scope='project', router_framework=True)))
        project = Project.model_validate({**design['project'], 'id': 'fallback'})
        props = {p.key: p.value for p in project.properties['qa']}
        self.assertEqual(props['publication.retryMaxElapsedSeconds'], 50)
        cases = validate_suite(project, project.test_suites['AI Resilience Lab'])
        delivery = next(c for c in cases if '503 · exhausted' in c['name'])
        self.assertEqual([a['activity'] for a in delivery['verifyOrder']][-3:], ['Catch-Error','Log-Error','Fallback-End'])
        for mode in ('Run','Debug'):
            for case in cases:
                result = asyncio.run(run_case(project, case, 'qa', props, mode, 5))
                self.assertEqual(check_case(case, result)['errors'], [], case['name'])
                if case is delivery:
                    self.assertEqual(result['output'], {'accepted': False})
                    waits = [s['simulatedDelaySeconds'] for s in result['trace'] if 'simulatedDelaySeconds' in s]
                    self.assertEqual(waits, [15, 30])
            changed = {**props, 'publication.retryCount': 0}
            result = asyncio.run(run_case(project, delivery, 'qa', changed, mode, 5))
            self.assertFalse(check_case(delivery, result)['passed'])

    def test_handler_precedence_and_typed_catches(self):
        nodes = [{'id':'Source','type':'start','config':{}},
                 {'id':'Typed','type':'catch','config':{'catchAll':False,'errorCode':'503'}},
                 {'id':'Default','type':'catch','config':{'catchAll':True}},
                 {'id':'Reject','type':'rethrow','config':{}},
                 {'id':'Fallback','type':'end','config':{}}]
        edges = [{'source':'Typed','target':'Fallback','type':'success'},
                 {'source':'Default','target':'Reject','type':'success'}]
        tasks = {'Router':{'activities':nodes,'transitions':edges}}
        def route(code):
            path, status = exception_path(tasks, ('Router','Source'), [], {'type':'HttpError','code':code})
            return [a for _,a in path],status
        self.assertEqual(route('503'), (['Typed','Fallback'],'completed'))
        self.assertEqual(route('403'), (['Default','Reject'],'failed'))
        edges.append({'source':'Source','target':'Fallback','type':'error'})
        self.assertEqual(route('403'), (['Fallback'],'completed'))

    def test_inherited_and_dynamic_retry_values(self):
        item = {'type':'http','config':{'advanced':{'retryCount':'${input.request.count}'}}}
        project = {'active_environment':'qa','properties':{'qa':[{'key':'advanced.retryEnabled','value':True}]}}
        self.assertIsNone(retry_profile(item,project))
        self.assertEqual(retry_profile(item,project,{'request':{'count':4}}).count,4)
        item['config']['errorPolicy'] = {'action':'retry','retryCount':3,'retryDelay':2000,'retryMaxElapsedSeconds':4}
        self.assertEqual(retry_profile(item,project).count,1)
        item['config']['errorPolicy']['retryJitter'] = True
        self.assertIsNone(retry_profile(item,project))

    def test_custom_rethrow(self):
        cases = self.lab('Receive orders from EMS queue ORDERS. Parse JSON. Send to Kafka topic test.out. '
                         'On error log and rethrow.')
        self.assertEqual([r['activity'] for r in cases[-1]['verifyOrder']][-3:], ['Catch-Error','Log-Error','Rethrow-Error'])
        self.assertEqual(cases[-1]['expectedStatus'],'failed')

    def lab(self, requirement):
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            design = asyncio.run(build_design(AIBuildRequest(requirement=requirement, scope='project', router_framework=True)))
        project = Project.model_validate({**design['project'], 'id': 'orders'})
        suite = project.test_suites['AI Resilience Lab']
        cases = validate_suite(project, suite)
        for case in cases:
            for mode in ('Run', 'Debug'):
                with self.subTest(name=case['name'], mode=mode):
                    observation = asyncio.run(run_case(project, case, 'local', {}, mode, 5))
                    self.assertEqual(check_case(case, observation)['errors'], [])
        return cases

    def test_nested_failure_confirmation_and_retry_paths(self):
        cases = self.lab('Receive orders from Kafka topic orders.in. Parse JSON. Send to GCP Pub/Sub topic orders.out. '
                         'Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff.')
        self.assertEqual(len(cases), 16)
        def find(fragment):
            return next(c for c in cases if fragment in c['name'])
        def counts(case):
            return {row['activity']: row['times'] for row in case['verify']}
        nested = find('Transformation-Start')
        self.assertEqual([r['activity'] for r in nested['verifyOrder']][-4:],
                         ['Transformation', 'Transformation-Start', 'Catch-Router-Fault', 'Rethrow-Router-Fault'])
        self.assertEqual(counts(nested)['Publication'], 0)
        self.assertEqual(counts(nested)['Confirm-Source-Message'], 0)
        self.assertEqual(counts(find('503 · exhausted'))['Pub-Sub-Publisher'], 4)
        self.assertEqual(counts(find('403 · no retry'))['Pub-Sub-Publisher'], 1)
        self.assertEqual(counts(find('429 · recover'))['Confirm-Source-Message'], 1)
        self.assertEqual(counts(find('Confirm-Source-Message'))['Pub-Sub-Publisher'], 1)

    def test_conditional_routes_and_business_rejection(self):
        source = 'Receive orders from Kafka topic test.in. Parse JSON. '
        branches = self.lab(source + 'If amount is at least 1000, send to Kafka topic orders.high, otherwise send to Kafka topic orders.low.')
        self.assertEqual(sum('healthy delivery' in c['name'] for c in branches), 2)
        gated = self.lab(source + 'Skip orders when status is CANCELLED. Amount must be positive. Send to Kafka topic test.out.')
        settled = [c for c in gated if 'confirm without publishing' in c['name']]
        self.assertEqual(len(settled), 2)
        for case in settled:
            checks = {row['activity']: row['times'] for row in case['verify']}
            self.assertEqual(checks['Publication'], 0)
            self.assertEqual(checks['Confirm-Source-Message'], 1)

    def test_selective_delivery(self):
        requirement = ('Receive orders from Kafka topic orders.in. Parse JSON. Send to GCP Pub/Sub topic orders.out. '
                       'Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff.')
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            design = asyncio.run(build_design(AIBuildRequest(requirement=requirement, scope='project', router_framework=True)))
        project = Project.model_validate({**design['project'], 'id': 'orders'})
        suite = project.test_suites['AI Retry checks']
        cases = validate_suite(project, suite)
        self.assertEqual(len(cases), 4)
        for case in cases:
            for mode in ('Run', 'Debug'):
                with self.subTest(name=case['name'], mode=mode):
                    obs = asyncio.run(run_case(project, case, 'local', {}, mode, 5))
                    self.assertEqual(check_case(case, obs)['errors'], [])
                    waits = [step['simulatedDelaySeconds'] for step in obs['trace'] if 'simulatedDelaySeconds' in step]
                    self.assertEqual(waits, [] if case['name'].startswith('403') else [15, 30, 60])
        with self.assertRaisesRegex(ValueError, 'simulateRetryDelays'):
            validate_suite(project, {'cases': [dict(suite['cases'][0], simulateRetryDelays='true')]})

    def test_elapsed_limit_and_normal_delay(self):
        plan = RetryPlan(True, {'retryEnabled': True, 'retryIntervalSeconds': 15, 'retryMaxElapsedSeconds': 25}, {})
        self.assertEqual(plan.delay(0, TimeoutError(), 0), 15)
        injected = TimeoutError()
        injected._mypyunit_retry_trace = {}
        self.assertEqual(plan.delay(0, injected, 0), 0)
        self.assertEqual(injected._mypyunit_retry_trace, {'simulatedDelaySeconds': 15})
        self.assertIsNone(plan.delay(1, injected, 0))

    def test_retry_filters(self):
        self.assertEqual(retry_options('only on HTTP 503, connection errors or 503 with fixed backoff.'),
                         {'retryBackoff': 'fixed', 'retryFaultTypes': '503,ConnectionError,HTTP_CONNECTIVITY'})
        for clause in ('only on permanent faults', 'except 403', 'only on 503 and something else'):
            with self.assertRaises(ValueError):
                retry_options(clause)
