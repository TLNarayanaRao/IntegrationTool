"""Control-flow integration flows: Call Task chains, transactions, parallel
routes, loops and incremental (watermark) synchronisation with retries.

Every flow runs through ``WorkflowRuntime.run`` (the Run path) and the main
ones also run through the exported Python engine to check parity.
"""
import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.models import Activity, GroupDefinition, Project, SharedResource, TaskDefinition, Transition
from app.runtime import WorkflowRuntime


def errors(result):
    return [entry['message'] for entry in result.logs if entry.get('level') == 'ERROR']


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier, config=config)


def chain(*ids):
    return [Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])]


def sqlite_db(folder, ddl='create table orders (id integer, total text)'):
    path = Path(folder) / 'flows.sqlite'
    connection = sqlite3.connect(path)
    connection.execute(ddl)
    connection.commit()
    connection.close()
    return path, SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(path)})


def rows(path, sql='select * from orders order by rowid'):
    connection = sqlite3.connect(path)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def run(project, task_id, payload, resources=None):
    task = next(t for t in project.tasks if t.id == task_id)
    resources = resources if resources is not None else {r.id: r for r in project.resources}
    return asyncio.run(WorkflowRuntime().run(task, payload, resources, project=project))


def run_exported(project, task_id, payload):
    """Run one task through the exported Python engine in a clean interpreter."""
    from app.raw_python import engine_python_files
    files = engine_python_files(project.model_dump(mode='json'), {'local': []})
    tasks = [name for name in files if name.startswith('application/tasks/task_')]
    module = next(name for name in tasks if name.endswith(f'_{task_id}.py'))[:-3].replace('/', '.')
    script = (
        'import asyncio, json, sys\n'
        f'from {module} import run\n'
        'from application.engine.json_exact import dumps_exact\n'
        'result = asyncio.run(run(json.loads(sys.stdin.read())))\n'
        'print(dumps_exact({"status": result.status, "output": result.output,'
        ' "errors": [e["message"] for e in result.logs if e.get("level") == "ERROR"]}, default=str))\n')
    with tempfile.TemporaryDirectory() as directory:
        for name, body in files.items():
            target = Path(directory, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        completed = subprocess.run([sys.executable, '-E', '-c', script], cwd=directory, input=json.dumps(payload),
                                   capture_output=True, text=True, timeout=60)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout.strip().splitlines()[-1])


def call_chain_project():
    """main -> level1 -> level2 -> leaf; the leaf rejects orders over the limit."""
    leaf = TaskDefinition(id='leaf', name='Leaf', kind='subtask', activities=[
        act('start', 'start'),
        act('reject', 'throw', message='Order rejected', errorType='ORDER_REJECTED', code='E42',
            details={'reason': 'limit', 'limit': 100}),
        act('end', 'end', inputMappings={'total': '${input.total}', 'approvedBy': 'leaf'})],
        transitions=[Transition(id='s-r', source='start', target='reject', type='success_condition',
                                condition='${input.total} > 100'),
                     Transition(id='s-e', source='start', target='end', type='success_no_match'),
                     Transition(id='r-e', source='reject', target='end')])
    level2 = TaskDefinition(id='level2', name='Level 2', kind='subtask', activities=[
        act('start', 'start'), act('call', 'call_task', taskId='leaf', inputMappings={'total': '${input.total}'}),
        act('end', 'end', inputMappings={'leaf': '${activities.call.output}'}),
        # Log and rethrow: the original fault type, code and details survive.
        act('catch', 'catch'), act('note', 'log', inputMappings={'message': 'concat("level 2 saw ", ${context.error.type})'}),
        act('rethrow', 'rethrow')],
        transitions=chain('start', 'call', 'end') + chain('catch', 'note', 'rethrow'))
    level1 = TaskDefinition(id='level1', name='Level 1', kind='subtask', activities=[
        act('start', 'start'), act('call', 'call_task', taskId='level2', inputMappings={'total': '${input.total}'}),
        act('end', 'end', inputMappings={'level2': '${activities.call.output}'})],
        transitions=chain('start', 'call', 'end'))
    main = TaskDefinition(id='main', name='Main', activities=[
        act('start', 'start'), act('call', 'call_task', taskId='level1', inputMappings={'total': '${input.total}'}),
        act('end', 'end', inputMappings={'answer': '${activities.call.output}'}),
        act('rejected', 'catch', catchAll=False, errorType='ORDER_REJECTED'),
        act('rejectedEnd', 'end', inputMappings={'type': '${context.error.type}', 'code': '${context.error.code}',
                                                  'details': '${context.error.details}', 'message': '${context.error.message}'}),
        act('other', 'catch', catchAll=True), act('otherEnd', 'end', inputMappings={'type': '${context.error.type}'})],
        transitions=chain('start', 'call', 'end') + chain('rejected', 'rejectedEnd') + chain('other', 'otherEnd'))
    return Project(id='flows-control', name='Flows', tasks=[main, level1, level2, leaf])


class CallChainTests(unittest.TestCase):
    def test_outputs_flow_back_through_three_levels(self):
        result = run(call_chain_project(), 'main', {'total': Decimal('12345678901234567.89') / 10 ** 15})
        self.assertEqual(result.status, 'completed', errors(result))
        leaf = result.output['answer']['level2']['leaf']
        self.assertEqual(leaf, {'total': Decimal('12.34567890123456789'), 'approvedBy': 'leaf'})

    def test_typed_fault_from_the_third_level_reaches_the_typed_catch(self):
        result = run(call_chain_project(), 'main', {'total': 250})
        self.assertEqual(result.status, 'completed', errors(result))
        self.assertEqual(result.output, {'type': 'ORDER_REJECTED', 'code': 'E42', 'message': 'Order rejected',
                                         'details': {'reason': 'limit', 'limit': 100}})
        self.assertIn('rejected', result.activity_outputs)
        self.assertNotIn('other', result.activity_outputs)
        self.assertTrue(any(entry.get('message') == 'level 2 saw ORDER_REJECTED' for entry in result.logs))
        # The intermediate tasks record their failure; the job is completed by the Catch.
        self.assertIn('error', result.task_outputs['level1'])

    def test_exported_engine_has_the_same_outputs_and_faults(self):
        project = call_chain_project()
        ok = run_exported(project, 'main', {'total': 5})
        self.assertEqual(ok['status'], 'completed', ok['errors'])
        self.assertEqual(ok['output']['answer']['level2']['leaf'], {'total': 5, 'approvedBy': 'leaf'})
        rejected = run_exported(project, 'main', {'total': 250})
        self.assertEqual(rejected['output'], {'type': 'ORDER_REJECTED', 'code': 'E42', 'message': 'Order rejected',
                                              'details': {'reason': 'limit', 'limit': 100}})


def transaction_project(path, resource, fail):
    audit = TaskDefinition(id='audit', name='Audit', kind='subtask', activities=[
        act('start', 'start'),
        act('write', 'jdbc', operation='insert', resourceId='db', sql='insert into orders(id, total) values (?, ?)',
            inputMappings={'parameters': ['${input.id}', 'audit']}),
        act('end', 'end')], transitions=chain('start', 'write', 'end'))
    main = TaskDefinition(id='main', name='Main', activities=[
        act('start', 'start'),
        act('insert', 'jdbc', operation='insert', resourceId='db', sql='insert into orders(id, total) values (?, ?)',
            inputMappings={'parameters': ['${input.id}', '${input.total}']}),
        act('audit', 'call_task', taskId='audit', inputMappings={'id': '${input.id}'}),
        act('check', 'throw', message='credit check failed', errorType='CREDIT') if fail else act('check', 'log', message='ok'),
        act('end', 'end', inputMappings={'ok': True}),
        act('catch', 'catch'), act('caught', 'end', inputMappings={'rolledBack': '${context.error.type}'})],
        transitions=chain('start', 'insert', 'audit', 'check', 'end') + chain('catch', 'caught'),
        groups=[GroupDefinition(id='tx', type='transaction_jdbc', name='Tx', member_activity_ids=['insert', 'audit', 'check'],
                                config={'resourceId': 'db'})])
    return Project(id='flows-tx', name='Tx', resources=[resource], tasks=[main, audit])


class TransactionTests(unittest.TestCase):
    def test_called_subtask_joins_the_jdbc_transaction(self):
        """Regression: the Sub Task opened its own connection, deadlocking SQLite
        (and committing independently on server databases)."""
        with tempfile.TemporaryDirectory() as folder:
            path, resource = sqlite_db(folder)
            failed = run(transaction_project(path, resource, True), 'main', {'id': 1, 'total': '10.00'})
            self.assertEqual(failed.status, 'completed', errors(failed))
            self.assertEqual(failed.output, {'rolledBack': 'CREDIT'})
            self.assertEqual(rows(path), [])
            committed = run(transaction_project(path, resource, False), 'main', {'id': 2, 'total': '20.00'})
            self.assertEqual(committed.status, 'completed', errors(committed))
            self.assertEqual(rows(path), [(2, '20.00'), (2, 'audit')])
            self.assertLess(max(float(e.get('durationMs') or 0) for e in committed.logs), 5000)

    def test_debug_mode_rolls_back_the_called_subtask_too(self):
        """Regression: Debug stepped into a Call Task with an empty transaction map,
        so the sub-task's write used its own connection outside the group."""
        from app.debugger import DebugManager

        async def debug(project, payload):
            manager = DebugManager(WorkflowRuntime())
            session = manager.start(project, 'main', payload, {r.id: r for r in project.resources}, {}, [],
                                    pause_on_error=False)['sessionId']
            return await manager.action(session, 'continue')

        with tempfile.TemporaryDirectory() as folder:
            path, resource = sqlite_db(folder)
            failed = asyncio.run(asyncio.wait_for(debug(transaction_project(path, resource, True), {'id': 1, 'total': '1'}), 30))
            self.assertEqual(failed['status'], 'completed', failed['logs'][-6:])
            self.assertEqual(failed['output'], {'rolledBack': 'CREDIT'})
            self.assertEqual(rows(path), [])
            committed = asyncio.run(asyncio.wait_for(debug(transaction_project(path, resource, False), {'id': 2, 'total': '2'}), 30))
            self.assertEqual(committed['status'], 'completed', committed['logs'][-6:])
            self.assertEqual(rows(path), [(2, '2'), (2, 'audit')])

    def test_exported_engine_rolls_back_the_called_subtask_too(self):
        with tempfile.TemporaryDirectory() as folder:
            path, resource = sqlite_db(folder)
            failed = run_exported(transaction_project(path, resource, True), 'main', {'id': 1, 'total': '1'})
            self.assertEqual(failed['output'], {'rolledBack': 'CREDIT'}, failed['errors'])
            self.assertEqual(rows(path), [])


class ParallelAndLoopFaultTests(unittest.TestCase):
    def test_fault_inside_a_called_task_in_a_loop_reaches_catch_with_its_type(self):
        child = TaskDefinition(id='child', name='Child', kind='subtask', activities=[
            act('start', 'start'),
            act('bad', 'throw', errorType='ITEM_INVALID',
                inputMappings={'message': 'concat("bad item ", ${input.n})', 'code': '${input.n}'}),
            act('end', 'end', inputMappings={'n': '${input.n}'})],
            transitions=[Transition(id='a', source='start', target='bad', type='success_condition', condition='${input.n} == 3'),
                         Transition(id='b', source='start', target='end', type='success_no_match'),
                         Transition(id='c', source='bad', target='end')])
        main = TaskDefinition(id='main', name='Main', activities=[
            act('start', 'start'), act('call', 'call_task', taskId='child', inputMappings={'n': '${vars.item}'}),
            act('end', 'end'), act('catch', 'catch', catchAll=False, errorType='ITEM_INVALID'),
            act('caught', 'end', inputMappings={'code': '${context.error.code}', 'message': '${context.error.message}'})],
            transitions=chain('start', 'call', 'end') + chain('catch', 'caught'),
            groups=[GroupDefinition(id='loop', type='for_each', name='Loop', member_activity_ids=['call'],
                                    config={'collection': '${input.items}', 'currentElementName': 'item'})])
        result = run(Project(id='loop', name='Loop', tasks=[main, child]), 'main', {'items': [1, 2, 3, 4]})
        self.assertEqual(result.status, 'completed', errors(result))
        self.assertEqual(result.output, {'code': '3', 'message': 'bad item 3'})

    def test_parallel_branch_fault_from_a_subtask_reaches_the_typed_catch(self):
        child = TaskDefinition(id='child', name='Child', kind='subtask', activities=[
            act('start', 'start'), act('bad', 'throw', message='inventory down', errorType='INVENTORY', code='503'),
            act('end', 'end')], transitions=chain('start', 'bad', 'end'))
        main = TaskDefinition(id='main', name='Main', activities=[
            act('start', 'start'), act('price', 'log', message='pricing'),
            act('stock', 'call_task', taskId='child'), act('join', 'log', message='joined'), act('end', 'end'),
            act('catch', 'catch', catchAll=False, errorType='INVENTORY'),
            act('caught', 'end', inputMappings={'type': '${context.error.type}', 'code': '${context.error.code}'})],
            transitions=[Transition(id='1', source='start', target='price'), Transition(id='2', source='start', target='stock'),
                         Transition(id='3', source='price', target='join'), Transition(id='4', source='stock', target='join'),
                         Transition(id='5', source='join', target='end')] + chain('catch', 'caught'))
        result = run(Project(id='par', name='Par', tasks=[main, child]), 'main', {})
        self.assertEqual(result.status, 'completed', errors(result))
        self.assertEqual(result.output, {'type': 'INVENTORY', 'code': '503'})
        self.assertNotIn('join', result.activity_outputs)


class Upstream:
    """Local REST service: fails each id the first ``failures`` times with 503."""

    def __init__(self, failures=1):
        self.calls, self.failures, self.lock = [], failures, threading.Lock()
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                with upstream.lock:
                    upstream.calls.append(body['id'])
                    attempt = upstream.calls.count(body['id'])
                status = 503 if attempt <= upstream.failures.get(body['id'], 0) else 201
                data = json.dumps({'id': body['id'], 'accepted': status == 201}).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/sync'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def watermark_project(folder, db, url):
    store = str(Path(folder) / 'watermarks.sqlite3')
    main = TaskDefinition(id='sync', name='Sync', activities=[
        act('timer', 'timer', runOnceOnLocalStart=True),
        act('read', 'basic', operation='watermark_read', watermarkNamespace='orders', watermarkKey='lastId',
            watermarkStore=store),
        act('query', 'jdbc', operation='query', resourceId='db',
            sql='select id, total, (select max(id) from orders) as high from orders where id > ? order by id',
            inputMappings={'parameters': ['default(${activities.read.output.watermark}, 0)']}),
        act('post', 'http', url=url, method='POST', bodyType='json', advanced={
            'retryEnabled': True, 'retryCount': 2, 'retryIntervalSeconds': 0},
            inputMappings={'body': {'id': '${vars.row.id}', 'total': '${vars.row.total}'}}),
        act('save', 'basic', operation='watermark_save', watermarkNamespace='orders', watermarkKey='lastId',
            watermarkStore=store, inputMappings={
                'watermark': '${activities.query.output.rows.0.high}',
                'expectedVersion': '${activities.read.output.version}'}),
        act('end', 'end', inputMappings={'saved': '${activities.save.output}'}),
        act('idle', 'end', inputMappings={'saved': None})],
        transitions=chain('timer', 'read', 'query', 'post') + chain('save', 'end') + [
            Transition(id='p-s', source='post', target='save', type='success_condition',
                       condition='${activities.query.output.rowCount} > 0'),
            Transition(id='p-i', source='post', target='idle', type='success_no_match')],
        groups=[GroupDefinition(id='each', type='for_each', name='Each', member_activity_ids=['post'],
                                config={'collection': '${activities.query.output.rows}', 'currentElementName': 'row'})])
    return Project(id='flows-sync', name='Sync', resources=[db], tasks=[main])


class IncrementalSyncTests(unittest.TestCase):
    def test_watermark_advances_only_after_every_row_is_delivered(self):
        with tempfile.TemporaryDirectory() as folder:
            path, db = sqlite_db(folder)
            connection = sqlite3.connect(path)
            connection.executemany('insert into orders values (?, ?)', [(1, '1.10'), (2, '2.20'), (3, '3.30')])
            connection.commit()
            connection.close()
            upstream = Upstream()
            try:
                project = watermark_project(folder, db, upstream.url)
                # Row 2 fails all three attempts (one try plus two retries).
                upstream.failures = {2: 3}
                failed = run(project, 'sync', {})
                self.assertEqual(failed.status, 'failed')
                self.assertEqual(upstream.calls, [1, 2, 2, 2])
                retry_logs = [e for e in failed.logs if 'retry' in str(e.get('message'))]
                self.assertEqual(len(retry_logs), 2)
                # Nothing was saved, so the next run starts from the beginning again.
                recovered = run(project, 'sync', {})
                self.assertEqual(recovered.status, 'completed', errors(recovered))
                self.assertEqual(upstream.calls[4:], [1, 2, 3])
                saved = recovered.output['saved']
                self.assertEqual((saved['saved'], saved['watermark'], saved['version']), (True, 3, 1))
                # Only new rows are sent afterwards; an idle run keeps the watermark.
                connection = sqlite3.connect(path)
                connection.execute('insert into orders values (4, ?)', ('4.40',))
                connection.commit()
                connection.close()
                delta = run(project, 'sync', {})
                self.assertEqual(upstream.calls[7:], [4])
                self.assertEqual((delta.output['saved']['watermark'], delta.output['saved']['version']), (4, 2))
                idle = run(project, 'sync', {})
                self.assertEqual(idle.status, 'completed', errors(idle))
                self.assertEqual(idle.output, {'saved': None})
                self.assertEqual(len(upstream.calls), 8)
            finally:
                upstream.close()


if __name__ == '__main__':
    unittest.main()
