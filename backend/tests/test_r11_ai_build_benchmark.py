"""Round 11: AI Build language gaps, measured end to end (understood, built with the right activities, verified).

Offline only: OPENAI_API_KEY is empty, so no provider is contacted. Run this module directly for the per-entry report.
Measured 2026-12-19 on the fixture: before this round 2/16 entries complete (the rest dropped the file destination,
the listing step, the HTTP enrichment call or the schedule); after it 16/16.
"""
import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

FIXTURE = Path(__file__).parent / 'fixtures' / 'ai_r11_build_benchmark.json'


def entries():
    return json.loads(FIXTURE.read_text(encoding='utf-8'))['entries']


def _activities(project):
    return [activity for task in project.get('tasks', []) for activity in task.get('activities', [])]


def _matches(activity, kind, operation, subset):
    config = activity.get('config') or {}
    if activity.get('type') != kind or config.get('operation') != operation:
        return False
    return all(str(config.get(key)) == str(value) for key, value in subset.items())


def score(entry, result):
    """Return (complete, reasons) for one developer result."""
    report = result['report']
    reasons = []
    if result['status'] != 'verified':
        reasons.append(f'status {result["status"]}')
    quality = report.get('quality') or {}
    allowed = entry.get('notReadyOnly')  # e.g. INSERT column names are not stated: review is correctly required
    if not quality.get('readyToDeploy') and not (
            allowed and quality.get('reasons') and all(allowed in reason for reason in quality['reasons'])):
        reasons.append('not ready: ' + '; '.join(quality.get('reasons') or ['no quality report']))
    tests = report.get('finalTests') or {}
    if not tests.get('total') or tests.get('passed') != tests.get('total'):
        reasons.append(f'tests {tests.get("passed")}/{tests.get("total")}')
    project = (result.get('proposal') or {}).get('project') or {}
    activities = _activities(project)
    required = list(entry['activities'])
    if entry.get('errorHandling'):
        required.append([*entry['errorHandling'], {}])
    for kind, operation, subset in required:
        if not any(_matches(a, kind, operation, subset) for a in activities):
            reasons.append(f'missing {kind}/{operation} {subset}')
    if entry.get('cron'):
        crons = [a['config'].get('cronExpression') for a in activities if a.get('type') == 'timer']
        if entry['cron'] not in crons:
            reasons.append(f'cron {crons} != {entry["cron"]}')
    return not reasons, reasons


async def _develop(text):
    from app import ai_developer
    from app.ai_developer import DeveloperJob, DeveloperRequest
    job = DeveloperJob(DeveloperRequest(requirement=text), 300)
    job.stopped = asyncio.Event()
    return await ai_developer.develop(job.request, job)


def measure():
    rows = []
    with patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
        for entry in entries():
            try:
                result = asyncio.run(_develop(entry['text']))
                complete, reasons = score(entry, result)
            except Exception as exc:  # a crash counts as incomplete in the report
                complete, reasons = False, [f'{type(exc).__name__}: {exc}'[:200]]
            rows.append({'id': entry['id'], 'gap': entry['gap'], 'complete': complete, 'reasons': reasons})
    return rows


class LanguageGapBenchmark(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = measure()

    def test_every_gap_requirement_is_built_and_verified(self):
        failed = {row['id']: row['reasons'] for row in self.rows if not row['complete']}
        print(f'\n[r11 benchmark] complete {len(self.rows) - len(failed)}/{len(self.rows)}')
        self.assertEqual(failed, {})


if __name__ == '__main__':
    results = measure()
    for row in results:
        print(('OK  ' if row['complete'] else 'MISS'), row['id'], row['gap'], '' if row['complete'] else row['reasons'])
    print(f'complete {sum(r["complete"] for r in results)}/{len(results)}', file=sys.stderr)
