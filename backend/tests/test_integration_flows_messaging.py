"""End-to-end messaging integration flows through the real runtime.

Every flow uses the in-memory design-time broker or a stubbed native bridge;
nothing contacts an external service. A "listener cycle" reproduces the
continuous starter loop in ``main._continuous_event_loop``: receive the
triggering message with a job delivery scope, run the job with that event,
then release whatever the job did not confirm.
"""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from app.kafka_payload import decode_kafka_value, encode_kafka_value
from app.models import Activity, GroupDefinition, Project, SharedResource, TaskDefinition, Transition


def errors(result):
    return [entry['message'] for entry in result.logs if entry.get('level') == 'ERROR']


def act(identifier, kind, **config):
    return Activity(id=identifier, type=kind, name=identifier, config=config)


def chain(*ids):
    return [Transition(id=f'{a}-{b}', source=a, target=b) for a, b in zip(ids, ids[1:])]


KAFKA = SharedResource(id='kafka', type='kafka', name='Kafka', config={'mode': 'memory'})
PUBSUB = SharedResource(id='pubsub', type='pubsub', name='PubSub', config={'mode': 'memory'})
JMS = SharedResource(id='jms', type='jms', name='JMS', config={'mode': 'memory'})


def project_for(*tasks, resources=(KAFKA, PUBSUB, JMS)):
    return Project(id='flows-messaging', name='Flows', resources=list(resources), tasks=list(tasks))


async def publish(runtime, project, technology, destination, data, resource=None, **extra):
    resource = resource or {'kafka': KAFKA, 'pubsub': PUBSUB, 'jms': JMS}[technology]
    operation = {'kafka': 'publish', 'pubsub': 'publish', 'jms': 'send_message'}[technology]
    task = TaskDefinition(id='publisher', name='Publisher', activities=[
        act('s', 'start'), act('p', technology, operation=operation, resourceId=resource.id,
                               destination=destination, data=data, **extra)], transitions=chain('s', 'p'))
    result = await runtime.run(task, {}, {r.id: r for r in project.resources}, project=project)
    assert result.status == 'completed', result.logs
    return result


async def listener_cycle(runtime, project, task):
    """One iteration of the Studio continuous listener loop (main.py)."""
    resources = {r.id: r for r in project.resources}
    starter = next(a for a in task.activities if not any(t.target == a.id for t in task.transitions))
    context = {'input': {}, 'vars': {}, 'last': {}, 'resources': resources, 'properties': {}, 'project': project,
               'runtime': runtime, 'logs': [], 'activities': {}, 'tasks': {task.id: {'name': task.name, 'activities': {}}},
               'context': {'taskId': task.id, 'activityId': '', 'environment': 'local', 'executionId': project.id},
               '_deliveryScope': set(), '_eventReceive': True}
    output = await runtime.execute_with_policy(starter, context)
    if not output.get('count'):
        return None
    try:
        return await runtime.run(task, output, resources, {}, starter.id, project, event_output=output,
                                 delivery_scope=context['_deliveryScope'])
    finally:
        await runtime.release_delivery_scope(context['_deliveryScope'])


def queued(runtime, technology, destination):
    return sum(len(queue) for key, queue in runtime.messages.items()
               if key.startswith(f'{technology}:') and key.endswith(f':{destination}'))


def router_task():
    """Kafka consume -> JSON parse -> route by type -> Kafka or Pub/Sub publish; poison -> DLQ."""
    return TaskDefinition(id='router', name='Router', activities=[
        act('consume', 'kafka', operation='receive', resourceId='kafka', destination='orders'),
        act('parse', 'json', operation='parse', inputMappings={'jsonString': '${activities.consume.output.messages.0.data}'}),
        act('toKafka', 'kafka', operation='publish', resourceId='kafka', destination='priority',
            inputMappings={'message': '${activities.parse.output}'}),
        act('toPubSub', 'pubsub', operation='publish', resourceId='pubsub', destination='standard',
            inputMappings={'data': '${activities.parse.output}'}),
        act('end', 'end'),
        act('catch', 'catch'),
        act('dlq', 'kafka', operation='publish', resourceId='kafka', destination='orders.dlq',
            inputMappings={'message': '${activities.consume.output.messages.0.data}',
                           'headers': {'error': '${context.error.message}'}}),
        act('end2', 'end'),
    ], transitions=[
        Transition(id='c-p', source='consume', target='parse'),
        Transition(id='p-k', source='parse', target='toKafka', type='success_condition', condition="${last.priority} == 'high'"),
        Transition(id='p-s', source='parse', target='toPubSub', type='success_no_match'),
        Transition(id='k-e', source='toKafka', target='end'), Transition(id='s-e', source='toPubSub', target='end'),
        Transition(id='x-d', source='catch', target='dlq'), Transition(id='d-e', source='dlq', target='end2'),
    ])


class KafkaRoutingFlowTests(unittest.TestCase):
    def test_route_and_commit_only_after_success_and_poison_to_dlq(self):
        from app.runtime import WorkflowRuntime
        task = router_task()
        project = project_for(task)

        async def scenario():
            runtime = WorkflowRuntime()
            amount = '{"id": 1, "priority": "high", "amount": 12345678901234567.89, "name": "Zo\\u00eb"}'
            await publish(runtime, project, 'kafka', 'orders', amount)
            await publish(runtime, project, 'kafka', 'orders', '{"id": 2, "priority": "low"}')
            await publish(runtime, project, 'kafka', 'orders', '{not json')
            results = [await listener_cycle(runtime, project, task) for _ in range(3)]
            return runtime, results

        runtime, results = asyncio.run(scenario())
        self.assertEqual([r.status for r in results], ['completed'] * 3, [r.logs for r in results if r.status != 'completed'])
        # High priority -> Kafka with exact decimal and Unicode intact.
        priority = runtime.messages[next(k for k in runtime.messages if k.endswith(':priority'))]
        self.assertEqual(len(priority), 1)
        self.assertEqual(priority[0]['data']['amount'], Decimal('12345678901234567.89'))
        self.assertEqual(priority[0]['data']['name'], 'Zo\u00eb')
        self.assertEqual(queued(runtime, 'pubsub', 'standard'), 1)
        # The poison message was dead-lettered with its error and committed.
        dlq = runtime.messages[next(k for k in runtime.messages if k.endswith(':orders.dlq'))]
        self.assertEqual(dlq[0]['data'], '{not json')
        self.assertIn('error', dlq[0]['attributes'])
        self.assertEqual(queued(runtime, 'kafka', 'orders'), 0)
        self.assertEqual(runtime.acknowledgements, {})

    def test_failed_job_leaves_the_triggering_record_for_redelivery(self):
        """Regression: the design-time broker dropped an "Auto" record when the job failed."""
        from app.runtime import WorkflowRuntime
        task = TaskDefinition(id='fails', name='Fails', activities=[
            act('consume', 'kafka', operation='receive', resourceId='kafka', destination='orders'),
            act('boom', 'throw', message='downstream unavailable', errorType='DOWNSTREAM')],
            transitions=chain('consume', 'boom'))
        project = project_for(task)

        async def scenario():
            runtime = WorkflowRuntime()
            await publish(runtime, project, 'kafka', 'orders', '{"id": 7}')
            first = await listener_cycle(runtime, project, task)
            remaining_after_failure = queued(runtime, 'kafka', 'orders')
            # Redelivery is the same record, and a fixed flow then commits it.
            task.activities[1] = act('boom', 'log', message='ok')
            second = await listener_cycle(runtime, project, task)
            return first, remaining_after_failure, second, queued(runtime, 'kafka', 'orders'), runtime

        first, remaining, second, after, runtime = asyncio.run(scenario())
        self.assertEqual(first.status, 'failed')
        self.assertEqual(remaining, 1)
        self.assertEqual(second.status, 'completed', errors(second))
        self.assertEqual(second.activity_outputs['consume']['output']['messages'][0]['data'], '{"id": 7}')
        self.assertEqual(after, 0)
        self.assertEqual(runtime.acknowledgements, {})

    def test_explicit_auto_commit_keeps_at_most_once_receipt(self):
        from app.runtime import WorkflowRuntime
        task = TaskDefinition(id='fails', name='Fails', activities=[
            act('consume', 'kafka', operation='receive', resourceId='kafka', destination='orders', enableAutoCommit=True),
            act('boom', 'throw', message='x')], transitions=chain('consume', 'boom'))
        project = project_for(task)

        async def scenario():
            runtime = WorkflowRuntime()
            await publish(runtime, project, 'kafka', 'orders', 'a')
            await listener_cycle(runtime, project, task)
            return queued(runtime, 'kafka', 'orders')

        self.assertEqual(asyncio.run(scenario()), 0)

    def test_receive_in_the_job_body_is_not_held_until_the_job_ends(self):
        """Only the triggering receipt waits for the job; a body receive settles at once."""
        from app.runtime import WorkflowRuntime
        task = TaskDefinition(id='drain', name='Drain', activities=[
            act('start', 'start'),
            act('read', 'kafka', operation='receive', resourceId='kafka', destination='batch', maxMessages=3),
            act('end', 'end')], transitions=chain('start', 'read', 'end'))
        project = project_for(task)

        async def scenario():
            runtime = WorkflowRuntime()
            for index in range(3):
                await publish(runtime, project, 'kafka', 'batch', str(index))
            result = await runtime.run(task, {}, {r.id: r for r in project.resources}, project=project)
            return result, queued(runtime, 'kafka', 'batch')

        result, remaining = asyncio.run(scenario())
        self.assertEqual(result.activity_outputs['read']['output']['count'], 3)
        self.assertEqual(result.status, 'completed', errors(result))
        self.assertEqual(remaining, 0)

    def test_pubsub_starter_acks_after_success_and_redelivers_after_failure(self):
        from app.runtime import WorkflowRuntime
        task = TaskDefinition(id='sub', name='Sub', activities=[
            act('pull', 'pubsub', operation='subscribe', resourceId='pubsub', destination='events'),
            act('check', 'throw', message='bad', errorType='REJECT')], transitions=chain('pull', 'check'))
        project = project_for(task)

        async def scenario():
            runtime = WorkflowRuntime()
            await publish(runtime, project, 'pubsub', 'events', {'id': 1})
            failed = await listener_cycle(runtime, project, task)
            pending = queued(runtime, 'pubsub', 'events')
            task.activities[1] = act('check', 'log', message='ok')
            done = await listener_cycle(runtime, project, task)
            return failed, pending, done, queued(runtime, 'pubsub', 'events')

        failed, pending, done, after = asyncio.run(scenario())
        self.assertEqual((failed.status, pending, done.status, after), ('failed', 1, 'completed', 0))


class KafkaCodecTests(unittest.TestCase):
    def test_json_serializer_round_trip_keeps_exact_decimals(self):
        """Regression: the JSON deserializer rounded decimal amounts through float."""
        value = {'amount': Decimal('12345678901234567.89'), 'rate': 0.1, 'name': 'Zo\u00eb', 'none': None}
        raw = encode_kafka_value(value, 'JSON')
        self.assertEqual(decode_kafka_value(raw, 'JSON'), value)


class JmsFlowTests(unittest.TestCase):
    def test_request_reply_with_correlation_and_timeout(self):
        from app.runtime import WorkflowRuntime
        service = TaskDefinition(id='service', name='Service', activities=[
            act('wait', 'jms', operation='wait_request', resourceId='jms', destination='quotes', receiveTimeout=2000),
            act('reply', 'jms', operation='reply_message', resourceId='jms',
                inputMappings={'data': {'quote': '${activities.wait.output.body.sku}', 'price': 9.5}})],
            transitions=chain('wait', 'reply'))
        client = TaskDefinition(id='client', name='Client', activities=[
            act('start', 'start'),
            act('ask', 'jms', operation='request_reply', resourceId='jms', destination='quotes', requestTimeout=2000,
                correlationId='corr-1', inputMappings={'data': {'sku': '${input.sku}'}}),
            act('end', 'end')], transitions=chain('start', 'ask', 'end'))
        project = project_for(service, client)
        resources = {r.id: r for r in project.resources}

        async def scenario():
            runtime = WorkflowRuntime()
            responder = asyncio.create_task(runtime.run(service, {}, resources, project=project))
            answered = await runtime.run(client, {'sku': 'ABC'}, resources, project=project)
            served = await responder
            client.activities[1].config['requestTimeout'] = 50
            timed_out = await runtime.run(client, {'sku': 'LATE'}, resources, project=project)
            return answered, served, timed_out, runtime

        answered, served, timed_out, runtime = asyncio.run(scenario())
        self.assertEqual(served.status, 'completed', errors(served))
        self.assertEqual(answered.status, 'completed', errors(answered))
        reply = answered.activity_outputs['ask']['output']
        self.assertEqual(reply['body'], {'quote': 'ABC', 'price': 9.5})
        self.assertEqual(reply['headers']['JMSCorrelationID'], 'corr-1')
        self.assertFalse(timed_out.activity_outputs['ask']['output']['received'])
        # The unanswered request does not stay queued for a later responder.
        self.assertEqual(queued(runtime, 'jms', 'quotes'), 0)
        self.assertEqual(runtime._jms_requests, {})

    def test_native_jms_receive_keeps_exact_decimal_bodies(self):
        """Regression: JSON message bodies from the bridge were parsed through float."""
        from app import runtime as runtime_module
        body = '{"amount": 12345678901234567.89, "qty": 1}'

        class Listener:
            class process:
                @staticmethod
                def poll():
                    return None

            def __init__(self):
                self.events = [{'event': 'listening'},
                               {'deliveryId': 'd1', 'body': body, 'headers': {'JMSMessageID': 'm1'}, 'properties': {}}]

            async def next_event(self):
                return self.events.pop(0)

            def receive_next(self, destination, options, timeout):
                assert destination == 'q'

            def close(self):
                pass

        async def settle(*_args, **_kwargs):
            return None

        def bulk_receive(_config, operation, _destination, _payload, _options):
            assert operation == 'receive'
            return {'received': True, 'headers': {'JMSMessageID': 'm2'},
                    'messages': [{'body': body, 'headers': {'JMSMessageID': 'm2'}, 'properties': {}}]}

        resource = SharedResource(id='jms', type='jms', name='JMS', config={'serverUrl': 'tcp://test:61616'})
        exact = Decimal('12345678901234567.89')
        for operation, options in (('receive_message', {}), ('queue_receiver', {'maxMessages': 5})):
            task = TaskDefinition(id='r', name='R', activities=[
                act('start', 'start'),
                act('get', 'jms', operation=operation, resourceId='jms', destination='q', receiveTimeout=1000, **options),
                act('end', 'end')], transitions=chain('start', 'get', 'end'))
            project = project_for(task, resources=(resource,))
            with patch.object(runtime_module, 'start_jms_listener', lambda *a, **k: Listener()), \
                    patch.object(runtime_module, 'settle_jms_delivery', settle), \
                    patch.object(runtime_module, 'execute_jms', bulk_receive):
                result = asyncio.run(runtime_module.WorkflowRuntime().run(task, {}, {'jms': resource}, project=project))
            self.assertEqual(result.status, 'completed', errors(result))
            output = result.activity_outputs['get']['output']
            self.assertEqual(output['body']['amount'], exact, operation)
            self.assertEqual(output['messages'][0]['data']['amount'], exact, operation)


class ClaimCheckAcrossQueueTests(unittest.TestCase):
    def test_store_publish_ticket_consume_and_retrieve_large_unicode_payload(self):
        from app.runtime import WorkflowRuntime
        with tempfile.TemporaryDirectory() as folder:
            store = TaskDefinition(id='store', name='Store', activities=[
                act('start', 'start'),
                act('claim', 'basic', operation='claim_check_store', claimDirectory=folder,
                    inputMappings={'payload': '${input}'}),
                act('send', 'kafka', operation='publish', resourceId='kafka', destination='tickets',
                    inputMappings={'message': '${activities.claim.output.ticket}'}),
                act('end', 'end')], transitions=chain('start', 'claim', 'send', 'end'))
            fetch = TaskDefinition(id='fetch', name='Fetch', activities=[
                act('consume', 'kafka', operation='receive', resourceId='kafka', destination='tickets'),
                act('retrieve', 'basic', operation='claim_check_retrieve', claimDirectory=folder, deleteOnRetrieve=True,
                    inputMappings={'ticket': '${activities.consume.output.messages.0.data}'}),
                act('end', 'end')], transitions=chain('consume', 'retrieve', 'end'))
            project = project_for(store, fetch)
            document = {'lines': [{'sku': f'SKU-{i}', 'text': 'Gr\u00fc\u00dfe \u2713 \u4e16\u754c', 'amount': Decimal('12345678901234567.89')}
                                  for i in range(20000)]}

            async def scenario():
                runtime = WorkflowRuntime()
                stored = await runtime.run(store, document, {r.id: r for r in project.resources}, project=project)
                fetched = await listener_cycle(runtime, project, fetch)
                return stored, fetched

            stored, fetched = asyncio.run(scenario())
            self.assertEqual(stored.status, 'completed', errors(stored))
            self.assertEqual(fetched.status, 'completed', errors(fetched))
            output = fetched.activity_outputs['retrieve']['output']
            self.assertEqual(output['payload'], document)
            self.assertTrue(output['deleted'])
            self.assertEqual([p.name for p in Path(folder).iterdir()], [])


class ResequencerToJdbcTests(unittest.TestCase):
    def test_out_of_order_messages_are_written_in_sequence(self):
        from app.runtime import WorkflowRuntime
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / 'ledger.sqlite'
            connection = sqlite3.connect(database)
            connection.execute('create table ledger (seq integer, body text)')
            connection.commit()
            connection.close()
            db = SharedResource(id='db', type='jdbc', name='DB', config={'driver': 'sqlite', 'url': str(database)})
            task = TaskDefinition(id='reseq', name='Reseq', activities=[
                act('consume', 'kafka', operation='receive', resourceId='kafka', destination='events'),
                act('order', 'basic', operation='resequence', stateFile=str(Path(folder) / 'state.sqlite'),
                    inputMappings={'correlationKey': '${activities.consume.output.messages.0.data.account}',
                                   'sequenceNumber': '${activities.consume.output.messages.0.data.seq}',
                                   'payload': '${activities.consume.output.messages.0.data}'}),
                act('end', 'end')], transitions=chain('consume', 'order', 'end'),
                groups=[])
            # Write each released record in order inside the same job.
            task.activities.insert(2, act('write', 'jdbc', operation='insert', resourceId='db',
                                          sql='insert into ledger(seq, body) values (?, ?)',
                                          inputMappings={'parameters': ['${vars.record.seq}', '${vars.record.body}']}))
            task.transitions = chain('consume', 'order', 'write', 'end')
            task.groups = [GroupDefinition(id='each', type='for_each', name='Each', member_activity_ids=['write'],
                                           config={'collection': '${activities.order.output.records}', 'currentElementName': 'record'})]
            project = project_for(task, resources=(KAFKA, db))

            async def scenario():
                runtime = WorkflowRuntime()
                for seq in (3, 1, 4, 2, 5):
                    await publish(runtime, project, 'kafka', 'events', {'account': 'A', 'seq': seq, 'body': f'b{seq}'})
                return [await listener_cycle(runtime, project, task) for _ in range(5)]

            results = asyncio.run(scenario())
            self.assertTrue(all(r.status == 'completed' for r in results), [r.logs for r in results if r.status != 'completed'])
            connection = sqlite3.connect(database)
            rows = connection.execute('select seq, body from ledger order by rowid').fetchall()
            connection.close()
            self.assertEqual(rows, [(1, 'b1'), (2, 'b2'), (3, 'b3'), (4, 'b4'), (5, 'b5')])


if __name__ == '__main__':
    unittest.main()
