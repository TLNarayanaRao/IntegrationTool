"""Every combination of transition types leaving one activity, in Run, Debug and the exported engine.

The expected branches come from the rules shown in Studio, written out here
independently of the runtime:

* Success runs whenever the activity succeeds, next to any condition that matches;
* every Success with condition whose condition is true runs;
* Otherwise runs only when no condition is true;
* Error runs only when the activity fails, and then nothing else runs.
"""
from __future__ import annotations

import unittest
from itertools import combinations
from pathlib import Path

from app.models import Project

from backend.tests.test_execution_parity_matrix import act, edge, matrix, task

EDGES = {
    'plain': ('success', ''),
    'over10': ('success_condition', '${input.v} > 10'),
    'over100': ('success_condition', '${input.v} > 100'),
    'otherwise': ('success_no_match', ''),
    'failed': ('error', ''),
}
SUBSETS = [subset for size in range(1, len(EDGES) + 1) for subset in combinations(EDGES, size)]


def flow(subset, fails: bool):
    source = act('source', 'throw', message='source failed', errorType='SOURCE') if fails else act('source', 'basic', operation='empty')
    return task(('bad-' if fails else 'ok-') + '-'.join(subset),
                [act('start', 'start'), source, *(act(name, 'basic', operation='empty') for name in subset),
                 act('join', 'basic', operation='empty'), act('end', 'end', inputMappings={'v': '${input.v}'})],
                [edge('start', 'source'), *(edge('source', name, *EDGES[name]) for name in subset),
                 *(edge(name, 'join') for name in subset), edge('join', 'end')])


def expected(subset, fails, value):
    if fails:
        return {'failed'} & set(subset)
    matched = {name for name, limit in (('over10', 10), ('over100', 100)) if name in subset and value > limit}
    conditional = matched or ({'otherwise'} & set(subset) if {'over10', 'over100'} & set(subset) or 'plain' not in subset else set())
    return conditional | ({'plain'} & set(subset))


def project(_folder: Path) -> Project:
    return Project(id='transition-types', name='Transition Types', active_environment='local',
                   tasks=[flow(subset, fails) for fails in (False, True) for subset in SUBSETS])


class TransitionTypes(unittest.TestCase):
    maxDiff = None

    def test_every_combination_follows_the_documented_branches_in_every_path(self):
        wanted = [(subset, False, value) for subset in SUBSETS for value in (5, 50, 500)] + [(subset, True, 5) for subset in SUBSETS]
        cases = [(('bad-' if fails else 'ok-') + '-'.join(subset), {'v': value}) for subset, fails, value in wanted]
        ran, _effects = matrix(self, 'transition-types', project, cases, debug_modes=('continue', 'step_in', 'breakpoints'))
        for (subset, fails, value), item in zip(wanted, ran):
            branches = expected(subset, fails, value)
            with self.subTest(edges=subset, fails=fails, value=value):
                self.assertEqual(set(item['activities']) & set(EDGES), branches)
                self.assertEqual(item['status'], 'failed' if fails and not branches else 'completed')
                self.assertEqual('end' in item['activities'], bool(branches))


if __name__ == '__main__':
    unittest.main()
