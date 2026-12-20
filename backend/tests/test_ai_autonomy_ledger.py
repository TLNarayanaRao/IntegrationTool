"""Assumption ledger: safe documented defaults instead of blocking questions, with overrides that replay.

Offline only: OPENAI_API_KEY is empty, so no provider is ever contacted.
"""
import json
import os
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import ai_autonomy
from app.main import app

OFFLINE = {'OPENAI_API_KEY': ''}
TERMINAL = ('completed', 'failed', 'cancelled')


def run(client, **body):
    response = client.post('/api/ai/develop', json=body)
    assert response.status_code == 202, response.text
    job = response.json()['jobId']
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        view = client.get(f'/api/ai/develop/{job}').json()
        if view['status'] in TERMINAL:
            return view
        time.sleep(0.02)
    raise AssertionError('job did not finish')


def ledger_entry(report, ident):
    return next(e for e in report['ledger'] if e['id'] == ident)


def config(project, task, activity):
    return next(a for t in project['tasks'] if t['name'] == task for a in t['activities'] if a['id'] == activity)['config']


class FieldDefaultTests(unittest.TestCase):
    def test_settings_named_elsewhere_in_the_requirement_are_used(self):
        project = {'name': 'Billing Export', 'tasks': []}
        task = {'name': 'Publication', 'input_schema': {'properties': {'value': {}}}}
        text = ('Every night at 2am read new invoices from the Postgres table billing.invoices and write them as CSV '
                'to the SFTP folder /outbound/invoices.')
        put = {'id': 'SFTP-Put', 'type': 'sftp', 'config': {'operation': 'put'}}
        choice = ai_autonomy.default_for_field(text, project, task, put, 'remotePath')
        self.assertEqual(choice['value'], '/outbound/invoices/${input.transactionId}.csv')
        self.assertEqual(choice['confidence'], 'medium')
        query = {'id': 'JDBC-Query', 'type': 'jdbc', 'config': {'operation': 'query'}}
        choice = ai_autonomy.default_for_field(text, project, task, query, 'sql')
        self.assertEqual(choice['value'], 'SELECT * FROM billing.invoices')
        # "new invoices" needs a watermark: the default is recorded as low confidence.
        self.assertEqual(choice['confidence'], 'low')
        self.assertIn('watermark', choice['statement'])

    def test_unknown_values_become_empty_environment_properties_never_invented(self):
        project = {'name': 'P', 'tasks': []}
        task = {'name': 'Publication', 'input_schema': {}}
        insert = {'id': 'JDBC-Create', 'type': 'jdbc', 'config': {'operation': 'insert'}}
        choice = ai_autonomy.default_for_field('Insert each return into the MySQL table returns.', project, task, insert, 'sql')
        self.assertEqual(choice['confidence'], 'low')
        self.assertRegex(choice['value'], r'^\$\{properties\.\w+\}$')
        self.assertIn('INSERT INTO returns', choice['statement'])
        key = choice['value'][len('${properties.'):-1]
        for env in ('local', 'dev', 'qa', 'pre', 'production'):
            row = next(r for r in project['properties'][env] if r['key'] == key)
            self.assertEqual(row['value'], '')

    def test_source_and_target_paths_are_told_apart(self):
        text = 'Every 10 minutes copy new files from the FTP folder /partner/out to the SFTP folder /archive/partner.'
        self.assertEqual(ai_autonomy._role_value(ai_autonomy._paths(text), text, 'source'), '/partner/out')
        self.assertEqual(ai_autonomy._role_value(ai_autonomy._paths(text), text, 'target'), '/archive/partner')
        # Listener and URL paths are never folder defaults.
        self.assertEqual(ai_autonomy._paths('Host POST /orders and call https://x.example.com/a/b.'), [])


class StructuralDefaultTests(unittest.TestCase):
    def test_vague_requirement_proceeds_with_low_confidence_defaults_and_stays_not_ready(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = run(client, requirement='Sync the tariffs over to the Quantrix ledger whenever somebody needs them.')
        result = view['result']
        report = result['report']
        self.assertEqual(result['status'], 'verified', report['remainingIssues'])
        self.assertFalse(report['questions']['blocking'])
        self.assertTrue(report['plan']['defaultedStructure'])
        target = ledger_entry(report, 'structure:target')
        self.assertEqual(target['confidence'], 'low')
        self.assertIn('Quantrix ledger', target['statement'])
        self.assertEqual(ledger_entry(report, 'structure:source')['value'], 'HTTP Listener POST /tariffs')
        # Low-confidence structure keeps the build out of "ready to deploy".
        self.assertFalse(report['quality']['readyToDeploy'])
        self.assertTrue(any('low-confidence' in reason for reason in report['quality']['reasons']))
        # The endpoint is an empty property, never an invented URL.
        rest = [a for t in result['proposal']['project']['tasks'] for a in t['activities'] if a['type'] == 'rest']
        self.assertTrue(rest)
        self.assertTrue(all(str(a['config'].get('url', '')).startswith('${properties.') for a in rest))

    def test_overrides_replay_the_build_and_are_recorded(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            view = run(client, requirement='Sync the tariffs over to the Quantrix ledger whenever somebody needs them.',
                       assumption_overrides={'structure:target': 'the Kafka topic tariffs.out'})
        report = view['result']['report']
        self.assertEqual(view['result']['status'], 'verified', report['remainingIssues'])
        kinds = {a['type'] for t in view['result']['proposal']['project']['tasks'] for a in t['activities']}
        self.assertIn('kafka', kinds)
        self.assertEqual(report['ledgerSummary']['unusedOverrides'], [])

    def test_truly_ambiguous_requirements_still_ask(self):
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            nothing = run(client, requirement='Please do something useful with the data.')
            somewhere = run(client, requirement='Sync the data from the old system somewhere every so often.')
            asked = run(client, requirement='Sync the tariffs over to the Quantrix ledger whenever somebody needs them.',
                        assumption_policy='ask')
        for view in (nothing, somewhere, asked):
            self.assertEqual(view['result']['status'], 'needs input')
            self.assertTrue(view['result']['report']['questions']['blocking'])
            self.assertIsNone(view['result']['proposal'])

    def test_field_overrides_replace_the_default(self):
        requirement = 'Consume messages from the RabbitMQ queue returns.inbound and insert each return into the MySQL table returns.'
        with patch.dict(os.environ, OFFLINE), TestClient(app) as client:
            first = run(client, requirement=requirement)
            entry = next(e for e in first['result']['report']['ledger'] if e['field'] == 'sql')
            self.assertEqual(entry['confidence'], 'low')
            sql = 'INSERT INTO returns (id, reason) VALUES (:id, :reason)'
            second = run(client, requirement=requirement, assumption_overrides={entry['id']: sql})
        report = second['result']['report']
        replayed = ledger_entry(report, entry['id'])
        self.assertEqual((replayed['source'], replayed['confidence'], replayed['value']), ('override', 'high', sql))
        self.assertEqual(config(second['result']['proposal']['project'], 'Publication', 'JDBC-Create')['sql'], sql)
        self.assertEqual(second['result']['status'], 'verified')
        self.assertTrue(report['quality']['readyToDeploy'], report['quality']['reasons'])


class LedgerUnitTests(unittest.TestCase):
    def test_overrides_are_bounded_and_marked(self):
        ledger = ai_autonomy.Ledger({'a': 'x' * 5000, 'b': '', 'c': {'nested': 1}})
        self.assertEqual(len(ledger.overrides['a']), ai_autonomy.MAX_OVERRIDE)
        self.assertNotIn('b', ledger.overrides)
        self.assertNotIn('c', ledger.overrides)
        entry = ledger.record('a', 'Setting', 'statement', value='default', confidence='low')
        self.assertEqual((entry['source'], entry['confidence']), ('override', 'high'))
        self.assertEqual(ledger.open(), [])

    def test_request_reply_flows_have_a_destination(self):
        ledger = ai_autonomy.Ledger()
        ai_autonomy.plan_assumptions(ledger, ['No destination is named. Publication keeps a placeholder.'],
                                     'Host POST /customers using an HTTP Listener. Parse JSON. Send response.')
        self.assertEqual(ledger.entries[0]['confidence'], 'medium')

    def test_overrides_survive_json(self):
        json.dumps(ai_autonomy.Ledger({'x': 'y'}).summary())


if __name__ == '__main__':
    unittest.main()
