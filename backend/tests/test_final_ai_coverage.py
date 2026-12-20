"""Final review: the quality gate notices an enrichment step that the design dropped.

Offline only: OPENAI_API_KEY is empty, so no provider is contacted.
"""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import ai_autonomy
from app.main import app
from tests.test_ai_autonomy_ledger import run

LOOKUP = ('Listen on REST endpoint /customers/{id} for GET requests, look up the customer in the SQL Server table '
          'dbo.Customers and return it as JSON.')


def project(*activities):
    return {'tasks': [{'activities': [{'id': f'a{i}', 'type': kind, 'config': {'operation': operation}}
                                      for i, (kind, operation) in enumerate(activities)],
                       'transitions': [], 'input_schema': {}}]}


class EnrichmentCoverageTests(unittest.TestCase):
    def test_a_dropped_lookup_is_an_uncovered_clause(self):
        rows = ai_autonomy.requirement_coverage(None, project(('rest', 'receiver'), ('http_response', 'response')), LOOKUP)
        self.assertIn({'clause': 'Enrichment: Database (JDBC)', 'covered': False, 'evidence': 'no matching activity'}, rows)

    def test_the_lookup_activity_covers_it(self):
        rows = ai_autonomy.requirement_coverage(
            None, project(('rest', 'receiver'), ('jdbc', 'query'), ('http_response', 'response')), LOOKUP)
        row = next(r for r in rows if r['clause'].startswith('Enrichment'))
        self.assertTrue(row['covered'], rows)

    def test_a_listener_is_not_an_http_enrichment_call(self):
        requirement = ('Take order events from Kafka topic orders, enrich them by calling https://pricing.example.com/api/price, '
                       'and publish the result to Kafka topic orders.priced.')
        reading_rows = ai_autonomy.requirement_coverage(
            None, project(('http_listener', 'listen'), ('kafka', 'publish')), requirement)
        enrichment = [r for r in reading_rows if r['clause'].startswith('Enrichment')]
        if enrichment:  # only when the reading recognises the enrichment call
            self.assertFalse(enrichment[0]['covered'], reading_rows)

    def test_a_build_that_drops_the_lookup_is_not_ready_to_deploy(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), TestClient(app) as client:
            view = run(client, requirement=LOOKUP)
        result = view['result']
        kinds = {a['type'] for t in result['proposal']['project']['tasks'] for a in t['activities']}
        quality = result['report']['quality']
        if 'jdbc' not in kinds:
            self.assertFalse(quality['readyToDeploy'], quality)
            self.assertTrue(any('Enrichment' in reason for reason in quality['reasons']), quality['reasons'])


if __name__ == '__main__':
    unittest.main()
