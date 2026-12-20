"""Fixed autonomy benchmark: requirements at four difficulty levels, run offline end to end.

The "heldout" split was never used to tune the developer; it is reported separately.
Measured before the autonomy features (2026-12-19, offline): tune 10/22 verified with no human input,
held-out 3/8. Thresholds below sit under the measured results after them (tune 22/22, held-out 8/8).
"""
import asyncio
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app import ai_developer
from app.ai_developer import DeveloperJob, DeveloperRequest

FIXTURE = Path(__file__).parent / 'fixtures' / 'ai_autonomy_benchmark.json'
THRESHOLDS = {'tune': 0.9, 'heldout': 0.85}


async def measure(text):
    job = DeveloperJob(DeveloperRequest(requirement=text), 300)
    job.stopped = asyncio.Event()
    result = await ai_developer.develop(job.request, job)
    report = result['report']
    return {'status': result['status'], 'passed': report['finalTests']['passed'], 'total': report['finalTests']['total'],
            'assumptions': report['ledgerSummary']['total'], 'open': report['ledgerSummary']['open'],
            'blocking': report['questions']['blocking'], 'ready': report['quality']['readyToDeploy']}


class AutonomyBenchmark(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(FIXTURE.read_text(encoding='utf-8'))
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            cls.results = {e['id']: {**asyncio.run(measure(e['text'])), 'split': e['split'], 'level': e['level']}
                           for e in cls.data['entries']}

    def test_fixture_shape(self):
        entries = self.data['entries']
        self.assertGreaterEqual(len(entries), 25)
        self.assertGreaterEqual(sum(e['split'] == 'heldout' for e in entries), 8)
        self.assertEqual({e['level'] for e in entries}, {'easy', 'medium', 'hard', 'vague'})
        self.assertEqual(len({e['id'] for e in entries}), len(entries))

    def test_completion_without_human_input(self):
        for split, threshold in THRESHOLDS.items():
            rows = [r for r in self.results.values() if r['split'] == split]
            verified = sum(r['status'] == 'verified' for r in rows)
            passed, total = sum(r['passed'] for r in rows), sum(r['total'] for r in rows)
            ready = sum(r['ready'] for r in rows)
            print(f'\n[benchmark] {split}: verified {verified}/{len(rows)}, tests {passed}/{total}, '
                  f'assumptions {sum(r["assumptions"] for r in rows)} (low open {sum(r["open"] for r in rows)}), '
                  f'ready to deploy {ready}/{len(rows)}')
            self.assertGreaterEqual(verified / len(rows), threshold, {k: v['status'] for k, v in self.results.items()})
            self.assertEqual(passed, total)
            self.assertFalse([k for k, r in self.results.items() if r['split'] == split and r['blocking']])


if __name__ == '__main__':
    unittest.main()
