"""Sub Task calls that cannot work end with a clear message, the same way in Run, Debug and the exported engine."""
from __future__ import annotations

import unittest
from pathlib import Path

from app.models import Project
from app.runtime import MAX_NESTED_CALLS

from backend.tests.test_execution_parity_matrix import act, chain, matrix, task

DEEP = 40


def flow(identifier, *middle, kind='subtask', **fields):
    first = act('start', 'start') if kind == 'subtask' else act('start', 'timer', operation='schedule')
    names = [first.id, *(item.id for item in middle), 'end']
    return task(identifier, [first, *middle, act('end', 'end', inputMappings={'done': 'true'})], chain(*names), kind=kind, **fields)


def call(target, **config):
    return act('call', 'call_task', operation='call', taskId=target, **config)


def project(_folder: Path) -> Project:
    same = [flow('same-1', package_path='P1'), flow('same-2', package_path='P2')]
    for item in same:
        item.name = 'Same'
    return Project(id='sub-task-calls', name='Sub Task Calls', active_environment='local', tasks=[
        flow('itself', call('itself')), flow('ping', call('pong')), flow('pong', call('ping')),
        flow('missing', call('nowhere')), flow('unset', call('')), flow('starter-call', call('timer')), flow('timer', kind='starter'),
        flow('ambiguous', call('Same')), flow('by-path', call('P2/Same')), *same,
        *(flow(f'level-{index}', call(f'level-{index + 1}')) for index in range(DEEP)), flow(f'level-{DEEP}')])


class SubTaskCalls(unittest.TestCase):
    maxDiff = None

    def test_calls_agree_in_every_path_and_name_the_problem(self):
        wanted = {'itself': f'{MAX_NESTED_CALLS}', 'ping': f'{MAX_NESTED_CALLS}', 'missing': 'was not found', 'unset': 'Sub Task',
                  'starter-call': 'Starter', 'ambiguous': 'Use the package too', 'by-path': None, 'level-0': None}
        ran, _effects = matrix(self, 'sub-task-calls', project, [(name, {}) for name in wanted], debug_modes=('continue', 'step_in'))
        for (name, text), item in zip(wanted.items(), ran):
            with self.subTest(name):
                self.assertEqual(item['status'], 'failed' if text else 'completed', str(item)[:500])
                if text:
                    self.assertIn(text, item['fault'])


if __name__ == '__main__':
    unittest.main()
