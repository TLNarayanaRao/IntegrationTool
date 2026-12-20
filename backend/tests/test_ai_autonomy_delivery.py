"""Edge-case contract tests, the quality scorecard and the delivery package.

Offline only: OPENAI_API_KEY is empty, so no provider is ever contacted.
"""
import io
import json
import os
import unittest
import zipfile
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import ai_autonomy
from app.main import app
from app.raw_python import validate_export_support
from tests.test_ai_autonomy_ledger import run

OFFLINE = {'OPENAI_API_KEY': ''}
PUBSUB = 'Receive orders from Kafka topic orders.in. Parse JSON. Send to GCP Pub/Sub topic orders.out.'


class EdgeCaseTests(unittest.TestCase):
    def test_variants_cover_unicode_length_empty_decimal_and_null(self):
        labels = [label for label, _, _ in ai_autonomy.edge_variants({'id': 'A1', 'amount': 25, 'ok': True})]
        self.assertEqual(labels, ['Unicode text is preserved', '1000-character text', 'Empty strings',
                                  'Decimal amounts keep their digits', 'Zero and negative numbers', 'Null values'])
        record = dict(ai_autonomy.edge_variants({'amount': 25})[0][1])
        self.assertEqual(record['amount'], 1234567.89)

    def test_edge_contract_suite_is_generated_kept_with_the_project_and_passes(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = run(client, requirement=PUBSUB)
            plain = run(client, requirement=PUBSUB, edge_cases=False)
        result = view['result']
        self.assertEqual(result['status'], 'verified', result['report']['remainingIssues'])
        suite = result['proposal']['project']['test_suites'][ai_autonomy.EDGE_SUITE]
        names = [case['name'] for case in suite['cases']]
        self.assertTrue(any('Unicode' in n for n in names) and any('Null values' in n for n in names), names)
        unicode_case = next(c for c in suite['cases'] if 'Unicode' in c['name'])
        # Where the value is observable at the publisher, it must arrive unchanged.
        self.assertEqual(unicode_case['assertions'][0]['equals'], ai_autonomy.UNICODE_TEXT)
        ran = {s['suite']: s for s in result['report']['finalTests']['suites']}
        self.assertEqual(ran[ai_autonomy.EDGE_SUITE]['passed'], ran[ai_autonomy.EDGE_SUITE]['total'])
        self.assertNotIn(ai_autonomy.EDGE_SUITE, plain['result']['proposal']['project']['test_suites'])


class ScorecardTests(unittest.TestCase):
    def scorecard(self, **overrides):
        ledger = ai_autonomy.Ledger()
        values = dict(status='verified', tests={'total': 10, 'passed': 10}, ledger=ledger,
                      hardening=[{'step': s} for s in ai_autonomy.HARDENING_STEPS],
                      options=ai_autonomy.hardening_options(None), coverage=[{'clause': 'x', 'covered': True}],
                      regressions=[], remaining=[], edge_findings=[])
        values.update(overrides)
        return values, ai_autonomy.scorecard(**values)

    def test_green_build_is_ready_to_deploy(self):
        _, card = self.scorecard()
        self.assertEqual((card['score'], card['readyToDeploy'], card['reasons']), (100, True, []))

    def test_each_gap_blocks_ready_to_deploy_with_a_reason(self):
        ledger = ai_autonomy.Ledger()
        ledger.record('field:x', 'Setting', 'guess', confidence='low', field='sql')
        cases = {
            'failing tests': dict(tests={'total': 10, 'passed': 9}),
            'no tests': dict(tests={'total': 0, 'passed': 0}),
            'status': dict(status='partially verified'),
            'coverage': dict(coverage=[{'clause': 'Rule on amount', 'covered': False}]),
            'assumption': dict(ledger=ledger),
            'regression': dict(regressions=[{'suite': 's'}]),
            'edge': dict(edge_findings=[{'case': 'c', 'detail': 'd'}]),
        }
        for label, override in cases.items():
            with self.subTest(label):
                _, card = self.scorecard(**override)
                self.assertFalse(card['readyToDeploy'])
                self.assertTrue(card['reasons'])
                self.assertLess(card['score'], 100)

    def test_coverage_finds_rules_mappings_and_schedules_in_the_design(self):
        project = {'tasks': [{'activities': [{'type': 'timer', 'config': {'cron': '0 6 * * *'}}],
                              'transitions': [{'condition': '${input.amount} > 100'}], 'input_schema': {}}]}
        rows = ai_autonomy.requirement_coverage(
            {'trigger': {'cron': '0 6 * * *'}, 'rules': [{'field': 'amount'}, {'field': 'region'}],
             'mappings': [{'source': 'a', 'target': 'totalAmount'}]}, project, '')
        self.assertEqual([r['covered'] for r in rows], [True, True, False, False])


class DeliveryPackageTests(unittest.TestCase):
    def test_package_contains_deployables_docs_and_no_credentials(self):
        requirement = ('Every night at 2am read invoices from the Postgres table billing.invoices and post them to '
                       'https://ledger.example.com/api/invoices.')
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            response = client.post('/api/ai/develop', json={'requirement': requirement})
            job = response.json()['jobId']
            from tests.test_ai_developer import wait_for
            view = wait_for(client, job, timeout=90)
            package = client.get(f'/api/ai/develop/{job}/package')
            missing = client.get('/api/ai/develop/unknown-job/package')
        self.assertEqual(view['result']['status'], 'verified', view['result']['report']['remainingIssues'])
        self.assertEqual(package.status_code, 200, package.text)
        self.assertEqual(package.headers['content-type'], 'application/zip')
        self.assertEqual(package.headers['cache-control'], 'no-store')
        self.assertEqual(missing.status_code, 404)
        archive = zipfile.ZipFile(io.BytesIO(package.content))
        names = archive.namelist()
        root = names[0].split('/')[0]
        self.assertTrue(root.endswith('-delivery'))
        for path in ('README.md', 'TEST-REPORT.md', 'test-report.json', 'CHANGES.md', 'quality.json', 'project/project.json'):
            self.assertIn(f'{root}/{path}', names)
        deployables = [n for n in names if n.startswith(f'{root}/deploy/')]
        self.assertTrue(any(n.endswith('.mpkg') or n.endswith('.mpackage') for n in deployables), deployables)
        quality = json.loads(archive.read(f'{root}/quality.json'))
        self.assertTrue(quality['checks']['mpackage']['ok'], quality['checks'])
        self.assertTrue(quality['checks']['exportSupport']['ok'], quality['checks'])
        self.assertTrue(quality['checks']['pythonEngine']['ok'], quality['checks'])
        project = json.loads(archive.read(f'{root}/project/project.json'))
        validate_export_support(project)
        for rows in project['properties'].values():
            for row in rows:
                if row['data_type'] == 'password':
                    self.assertEqual(row['value'], '')
        readme = archive.read(f'{root}/README.md').decode()
        self.assertIn('## Environment properties to supply', readme)
        self.assertIn('| password |', readme)
        self.assertIn('passed in Run and Debug', archive.read(f'{root}/TEST-REPORT.md').decode())

    def test_package_needs_a_delivered_draft(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            response = client.post('/api/ai/develop', json={'requirement': 'Please do something useful with the data.'})
            job = response.json()['jobId']
            from tests.test_ai_developer import wait_for
            view = wait_for(client, job)
            package = client.get(f'/api/ai/develop/{job}/package')
        self.assertEqual(view['result']['status'], 'needs input')
        self.assertEqual(package.status_code, 409)

    def test_secret_values_never_reach_the_package(self):
        project = {'name': 'Secret Test', 'tasks': [], 'resources': [], 'schemas': [],
                   'properties': {'dev': [{'key': 'dbPassword', 'value': 'hunter2-literal', 'data_type': 'password'},
                                          {'key': 'dbHost', 'value': 'db.internal', 'data_type': 'string'}]}}
        result = {'status': 'verified', 'report': {'plan': {'flows': []}, 'ledger': [], 'hardening': [],
                                                   'finalTests': {'passed': 0, 'total': 0, 'suites': []},
                                                   'iterations': [], 'properties': []}}
        body, info = ai_autonomy.delivery_package(project, result)
        archive = zipfile.ZipFile(io.BytesIO(body))
        for name in archive.namelist():
            self.assertNotIn(b'hunter2-literal', archive.read(name), name)
        self.assertEqual(info['name'], 'Secret-Test-delivery.zip')


if __name__ == '__main__':
    unittest.main()
