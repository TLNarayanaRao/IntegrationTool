"""Parallel work in a Sub Task belongs to the JDBC transaction and the critical section of its caller."""
import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from app.models import GroupDefinition, Project, SharedResource
from app.runtime import WorkflowRuntime
from tests.test_execution_parity_paths import act, chain, edge, run_path, starter, subtask, three_way


def insert(name, value):
    return act(name, 'jdbc', operation='insert', resourceId='db', sql='insert into orders(id, total) values (?, ?)',
               parameters=[value, 1])


def section(name, *members, parent=None, lock='orders'):
    return GroupDefinition(id=name, type='critical_section', name=name, member_activity_ids=list(members),
                           parent_group_id=parent, config={'lockName': lock, 'lockTimeoutSeconds': 5})


def in_transaction(name, sub):
    """Calls the Sub Task in a transaction, then fails when ``fail`` is set."""
    return starter(name, [
        act('start', 'start'), act('call', 'call_task', taskId=sub, inputMappings={'items': '${input.items}'}),
        act('check', 'throw', message='roll back', errorType='CHECK'), act('ok', 'basic', operation='empty'), act('end', 'end')],
        [edge('start', 'call'), edge('call', 'check', 'success_condition', '${input.fail}'),
         edge('call', 'ok', 'success_no_match'), edge('check', 'ok'), edge('ok', 'end')],
        groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx', member_activity_ids=['call', 'check', 'ok'],
                                config={'resourceId': 'db'})])


def build(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(folder / 'orders.sqlite') as connection:
        connection.execute('create table orders (id text, total integer)')
    connection.close()
    tasks = [
        subtask('branches', [act('start', 'start'), insert('a', 'a'), insert('b', 'b'), act('join', 'basic', operation='empty'), act('end', 'end')],
                [edge('start', 'a'), edge('start', 'b'), edge('a', 'join'), edge('b', 'join'), edge('join', 'end')]),
        subtask('items', [act('start', 'start'), insert('one', '${vars.currentElement}'), act('end', 'end')], chain('start', 'one', 'end'),
                groups=[GroupDefinition(id='each', type='parallel_for_each', name='Each', member_activity_ids=['one'],
                                        config={'source': '${input.items}', 'maxConcurrency': 3})]),
        in_transaction('txBranches', 'branches'), in_transaction('txItems', 'items'),
        subtask('locked', [act('start', 'start'), *(act(step, 'basic', operation='sleep', duration=60, unit='milliseconds') for step in 'ab'),
                           act('join', 'basic', operation='empty'), act('end', 'end', inputMappings={'done': '"yes"'})],
                [edge('start', 'a'), edge('start', 'b'), edge('a', 'join'), edge('b', 'join'), edge('join', 'end')],
                groups=[section('ga', 'a'), section('gb', 'b')]),
        starter('caller', [act('start', 'start'), act('call', 'call_task', taskId='locked'),
                           act('end', 'end', inputMappings={'done': '${activities.call.output.done}'})], chain('start', 'call', 'end'),
                groups=[section('outer', 'call')]),
        starter('nested', [act('start', 'start'), act('a', 'basic', operation='empty'), act('b', 'basic', operation='empty'), act('end', 'end')],
                chain('start', 'a', 'b', 'end'), groups=[section('out', 'a'), section('in', 'b', parent='out')]),
    ]
    return Project(id='called-parallel', name='Called parallel work', tasks=tasks, active_environment='local', properties={'local': []},
                   resources=[SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(folder / 'orders.sqlite')})])


def rows(folder):
    connection = sqlite3.connect(folder / 'orders.sqlite')
    try:
        return sorted(row[0] for row in connection.execute('select id from orders'))
    finally:
        connection.close()


class CalledParallelWorkTests(unittest.TestCase):
    def test_a_rollback_undoes_the_statements_of_parallel_branches(self):
        ran = three_way(self, build, [('txBranches', {'fail': True}), ('txItems', {'fail': True, 'items': ['x', 'y', 'z']})], rows)
        self.assertEqual([item['status'] for item in ran], ['failed', 'failed'])
        self.assertEqual([item['error'] for item in ran], ['roll back', 'roll back'])
        self.assertEqual(self.effects, [])

    def test_a_commit_keeps_them(self):
        ran = three_way(self, build, [('txBranches', {}), ('txItems', {'items': ['x', 'y', 'z']})], rows)
        self.assertEqual([item['status'] for item in ran], ['completed', 'completed'], ran)
        self.assertEqual(self.effects, ['a', 'b', 'x', 'y', 'z'])

    def test_a_section_with_the_lock_of_the_caller_does_not_wait_for_itself(self):
        started = time.monotonic()
        ran = three_way(self, build, [('caller', {}), ('nested', {})])
        self.assertEqual([item['status'] for item in ran], ['completed', 'completed'], ran)
        self.assertEqual(ran[0]['output'], {'done': 'yes'})
        self.assertLess(time.monotonic() - started, 30)

    def test_parallel_branches_and_other_jobs_still_enter_one_after_the_other(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            project = build(Path(folder, 'p'))

            async def main():
                runtime, started = WorkflowRuntime(), time.monotonic()
                results = await asyncio.gather(*(run_path(project, 'caller', {}, runtime) for _ in range(3)))
                return results, time.monotonic() - started
            results, elapsed = asyncio.run(main())
        self.assertEqual([item['status'] for item in results], ['completed'] * 3, json.dumps(results)[:900])
        self.assertGreaterEqual(elapsed, .34)  # six sleeps of 60 ms, never two at a time


if __name__ == '__main__':
    unittest.main()
