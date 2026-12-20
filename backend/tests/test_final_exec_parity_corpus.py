"""Extra Run / Debug / exported-engine parity cases not covered by the matrix corpus.

Uses the driver in test_execution_parity_matrix (every case through Run, four
Debug modes and the exported engine in a clean interpreter, side effects
compared exactly):

* Catch / error transitions inside a For Each loop and inside parallel branches;
* a JDBC transaction that rolls back work done by a nested Call Task;
* a large (multi-megabyte) binary payload written and read back;
* an HTTP-listener-started task answering with error responses;
* an in-memory message consumer with de-duplication and a retry group.
"""
from __future__ import annotations

import base64
import hashlib
import json
import unittest
from pathlib import Path

from app.models import GroupDefinition, Project, SharedResource, TaskVariable

from backend.tests.test_execution_parity_matrix import act, assign, chain, edge, matrix, sqlite_resource, task

BLOB = bytes(range(256)) * (6 * 1024)  # 1.5 MiB, every byte value
BLOB64 = base64.b64encode(BLOB).decode()


def corpus_project(folder: Path) -> Project:
    tasks = [
        # Catch inside a loop: an item fault is routed by an error transition
        # inside the For Each body, the loop continues.
        task('loop-catch', [act('start', 'start'), act('pick', 'basic', operation='empty'),
                            act('check', 'throw', message='bad item', errorType='BAD_ITEM'),
                            assign('good', 'ok', 'concat(${vars.ok}, ${vars.currentElement}, ",")'),
                            assign('bad', 'failed', 'concat(${vars.failed}, ${vars.currentElement}, ":", ${context.error.type}, ",")'),
                            act('next', 'basic', operation='empty'),
                            act('end', 'end', inputMappings={'ok': '${vars.ok}', 'failed': '${vars.failed}'})],
             [edge('start', 'pick'), edge('pick', 'check', 'success_condition', '${vars.currentElement} > 99'),
              edge('pick', 'good', 'success_no_match'), edge('check', 'good'), edge('check', 'bad', 'error'),
              edge('good', 'next'), edge('bad', 'next'), edge('next', 'end')],
             task_variables=[TaskVariable(name='ok', data_type='string', value=''),
                             TaskVariable(name='failed', data_type='string', value='')],
             groups=[GroupDefinition(id='each', type='for_each', name='Each',
                                     member_activity_ids=['pick', 'check', 'good', 'bad', 'next'],
                                     config={'source': '${input.items}'})]),
        # A fault in a loop body with no local route escapes to the task Catch.
        task('loop-escape', [act('start', 'start'),
                             assign('count', 'n', 'add(${vars.n}, 1)'),
                             act('boom', 'throw', message='stop at 2', errorType='STOP'),
                             act('next', 'basic', operation='empty'),
                             act('end', 'end', inputMappings={'n': '${vars.n}'}),
                             act('catch', 'catch'),
                             act('caught', 'end', inputMappings={'type': '${context.error.type}', 'n': '${vars.n}'})],
                  [edge('start', 'count'), edge('count', 'boom', 'success_condition', '${vars.currentElement} == 2'),
                   edge('count', 'next', 'success_no_match'), edge('boom', 'next'), edge('next', 'end'),
                   edge('catch', 'caught')],
                  task_variables=[TaskVariable(name='n', data_type='integer', value=0)],
                  groups=[GroupDefinition(id='each', type='for_each', name='Each', member_activity_ids=['count', 'boom', 'next'],
                                          config={'source': '${input.items}'})]),
        # A fault in one parallel branch, caught by the task Catch after the siblings settle.
        task('parallel-catch', [act('start', 'start'), assign('a', 'x', '1'),
                                act('b', 'throw', message='branch b failed', errorType='BRANCH'),
                                act('join', 'basic', operation='empty'),
                                act('end', 'end', inputMappings={'x': '${vars.x}'}),
                                act('catch', 'catch'),
                                act('caught', 'end', inputMappings={'type': '${context.error.type}',
                                                                    'message': '${context.error.message}'})],
                     [edge('start', 'a'), edge('start', 'b'), edge('a', 'join'), edge('b', 'join'), edge('join', 'end'),
                      edge('catch', 'caught')],
                     task_variables=[TaskVariable(name='x', data_type='integer', value=0)]),
        # A branch-local error transition: the failing branch is handled, the join still runs.
        task('parallel-route', [act('start', 'start'), assign('a', 'x', '1'),
                                act('b', 'throw', message='branch b failed', errorType='BRANCH'),
                                assign('handled', 'y', '7'),
                                act('join', 'basic', operation='empty'),
                                act('end', 'end', inputMappings={'x': '${vars.x}', 'y': '${vars.y}'})],
                     [edge('start', 'a'), edge('start', 'b'), edge('a', 'join'), edge('b', 'join'),
                      edge('b', 'handled', 'error'), edge('handled', 'join'), edge('join', 'end')],
                     task_variables=[TaskVariable(name='x', data_type='integer', value=0),
                                     TaskVariable(name='y', data_type='integer', value=0)]),
        # Transaction rollback with a nested Call Task that also writes.
        task('tx-nested', [act('start', 'start'),
                           act('insert', 'jdbc', operation='insert', resourceId='db',
                               sql='insert into orders(id, total) values (?, ?)',
                               inputMappings={'parameters': ['${input.id}', '"1"']}),
                           act('call', 'call_task', taskId='tx-child', inputMappings={'id': '${input.id}', 'fail': '${input.fail}'}),
                           act('end', 'end', inputMappings={'child': '${activities.call.output}'}),
                           act('catch', 'catch'),
                           act('rows', 'jdbc', operation='query', resourceId='db', sql='select id, total from orders order by id'),
                           act('caught', 'end', inputMappings={'type': '${context.error.type}',
                                                               'rows': '${activities.rows.output.rows}'})],
                  chain('start', 'insert', 'call', 'end') + chain('catch', 'rows', 'caught'),
                  groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx',
                                          member_activity_ids=['insert', 'call'], config={'resourceId': 'db'})]),
        task('tx-child', [act('start', 'start'),
                          act('insert', 'jdbc', operation='insert', resourceId='db',
                              sql='insert into orders(id, total) values (?, ?)',
                              inputMappings={'parameters': ['concat(${input.id}, "-child")', '"2"']}),
                          act('boom', 'throw', message='child failed', errorType='CHILD'),
                          act('end', 'end', inputMappings={'ok': 'true'})],
             [edge('start', 'insert'), edge('insert', 'boom', 'success_condition', '${input.fail} == true'),
              edge('insert', 'end', 'success_no_match'), edge('boom', 'end')], kind='subtask'),
        # Large binary payload through a file round trip.
        task('large-binary', [act('start', 'start'),
                              act('write', 'file', operation='write', createDirectories=True, overwrite=True,
                                  contentType='binary',
                                  inputMappings={'filePath': '"out/large.bin"', 'binaryContent': '${input.blob}'}),
                              act('read', 'file', operation='read', readAs='Binary',
                                  inputMappings={'filePath': '"out/large.bin"'}),
                              act('end', 'end', inputMappings={'size': '${activities.read.output.size}',
                                                               'content': '${activities.read.output.binaryContent}'})],
                     chain('start', 'write', 'read', 'end')),
        # In-memory consumer: the same message twice, de-duplicated, with a retry group.
        task('consumer', [act('start', 'start'),
                          act('seed1', 'amqp', operation='send', resourceId='mq', queueName='final.exec.in',
                              inputMappings={'body': '${input.message}'}),
                          act('seed2', 'amqp', operation='send', resourceId='mq', queueName='final.exec.in',
                              inputMappings={'body': '${input.message}'}),
                          act('r1', 'amqp', operation='receive', resourceId='mq', queueName='final.exec.in',
                              acknowledgeMode='Auto', receiveTimeout=2000),
                          act('d1', 'basic', operation='deduplicate', messageKey='${activities.r1.output.body}'),
                          act('r2', 'amqp', operation='receive', resourceId='mq', queueName='final.exec.in',
                              acknowledgeMode='Auto', receiveTimeout=2000),
                          act('d2', 'basic', operation='deduplicate', messageKey='${activities.r2.output.body}'),
                          assign('attempt', 'tries', 'add(${vars.tries}, 1)'),
                          act('flaky', 'throw', message='flaky', errorType='FLAKY'),
                          act('ok', 'basic', operation='empty'),
                          act('end', 'end', inputMappings={'first': '${activities.d1.output.duplicate}',
                                                           'second': '${activities.d2.output.duplicate}',
                                                           'body': '${activities.r2.output.body}',
                                                           'tries': '${vars.tries}'})],
                 [edge('start', 'seed1'), edge('seed1', 'seed2'), edge('seed2', 'r1'), edge('r1', 'd1'),
                  edge('d1', 'r2'), edge('r2', 'd2'), edge('d2', 'attempt'),
                  edge('attempt', 'flaky', 'success_condition', '${vars.tries} < 2'),
                  edge('attempt', 'ok', 'success_no_match'), edge('flaky', 'ok'), edge('ok', 'end')],
                 task_variables=[TaskVariable(name='tries', data_type='integer', value=0)],
                 groups=[GroupDefinition(id='again', type='repeat_on_error', name='Again',
                                         member_activity_ids=['attempt', 'flaky', 'ok'],
                                         config={'maxRetries': 3, 'retryDelay': 0,
                                                 'stopCondition': '${vars.tries} >= 3'})]),
        # HTTP-listener-started task: error responses chosen by the payload.
        task('http-errors', [act('listen', 'http_listener', path='/orders', methods='POST'),
                             act('reject', 'http_response', statusCode=422,
                                 inputMappings={'body': {'error': '"missing id"'}}),
                             act('boom', 'throw', message='server side', errorType='SERVER'),
                             act('reply', 'http_response', statusCode=201, inputMappings={'body': {'id': '${input.body.id}'}}),
                             act('catch', 'catch'),
                             act('fault', 'http_response', statusCode=500,
                                 inputMappings={'body': {'type': '${context.error.type}'}})],
                     [edge('listen', 'reject', 'success_condition', '${input.body.id} == ""'),
                      edge('listen', 'boom', 'success_condition', '${input.body.id} == "crash"'),
                      edge('listen', 'reply', 'success_no_match'), edge('boom', 'reply'), edge('catch', 'fault')]),
    ]
    return Project(id='final-exec-corpus', name='Final Exec Corpus', tasks=tasks, active_environment='local',
                   resources=[sqlite_resource(folder),
                              SharedResource(id='mq', type='amqp', name='MQ',
                                             config={'mode': 'memory', 'brokerType': 'RabbitMQ', 'amqpVersion': 'AMQP-0-9-1'})])


CASES = [
    ('loop-catch', {'items': [1, 100, 2, 200]}), ('loop-catch', {'items': []}),
    ('loop-escape', {'items': [1, 2, 3]}),
    ('parallel-catch', {}), ('parallel-route', {}),
    ('tx-nested', {'id': 'a', 'fail': False}), ('tx-nested', {'id': 'b', 'fail': True}),
    ('large-binary', {'blob': BLOB64}),
    ('consumer', {'message': '{"orderId":"SO-1"}'}),
    ('http-errors', {'body': {'id': ''}}), ('http-errors', {'body': {'id': 'crash'}}),
    ('http-errors', {'body': {'id': 'o-1'}}),
]


class FinalExecParityCorpus(unittest.TestCase):
    maxDiff = None

    def test_extended_corpus_agrees_in_every_path(self):
        ran, effects = matrix(self, 'final-exec', corpus_project, CASES)
        results = {f'{task_id}:{json.dumps(payload, sort_keys=True)[:60]}': item for (task_id, payload), item in zip(CASES, ran)}
        # Pin the agreed answers so the paths cannot agree on a wrong one.
        self.assertEqual(effects['out/large.bin'], hashlib.sha256(BLOB).hexdigest())
        large = next(item for (task_id, _), item in zip(CASES, ran) if task_id == 'large-binary')
        self.assertEqual(large['status'], 'completed', str(large)[:2000])
        self.assertEqual(base64.b64decode(large['output']['content']), BLOB)
        self.assertEqual(results['loop-catch:' + json.dumps(CASES[0][1], sort_keys=True)[:60]]['output'],
                         {'ok': '1,2,', 'failed': '100:BAD_ITEM,200:BAD_ITEM,'})
        self.assertEqual(results['loop-escape:{"items": [1, 2, 3]}']['output'], {'type': 'STOP', 'n': 2})
        self.assertEqual(results['parallel-catch:{}']['output'], {'type': 'BRANCH', 'message': 'branch b failed'})
        self.assertEqual(results['parallel-route:{}']['output'], {'x': 1, 'y': 7})
        # The nested Call Task's insert is rolled back with the parent's.
        self.assertEqual(results['tx-nested:{"fail": true, "id": "b"}']['output']['rows'],
                         [{'id': 'a', 'total': '1'}, {'id': 'a-child', 'total': '2'}])
        self.assertEqual(effects['flows.sqlite'], {'orders': [['a', '1'], ['a-child', '2']]})
        consumer = results['consumer:{"message": "{\\"orderId\\":\\"SO-1\\"}"}']['output']
        self.assertEqual((consumer['first'], consumer['second'], consumer['tries']), (False, True, 2))
        statuses = [item['output'].get('statusCode') for (task_id, _), item in zip(CASES, ran) if task_id == 'http-errors']
        self.assertEqual(statuses, [422, 500, 201])


if __name__ == '__main__':
    unittest.main()
