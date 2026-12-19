import asyncio
import unittest

from app.faults import MinaFault
from app.kafka_payload import kafka_assignment
from app.models import Activity, SharedResource
from app.runtime import WorkflowRuntime
from backend.tests import test_python_mapper_parity as parity


class ActivityInputIntegrity(unittest.TestCase):
    def test_mapped_message_is_data_in_run_debug_and_engine(self):
        check = parity.PythonMapperParityTests()
        project = check.project(input_mappings={'result.body': '${last.messages[1].data}',
                                                'result.offset': '${last.offset}'})
        project['resources'] = [dict(id='k', name='Kafka', type='kafka', config={'mode': 'memory'})]
        task = project['tasks'][0]
        task['activities'][1:1] = [
            dict(id='Send', name='Send', type='kafka', config=dict(
                operation='send', resourceId='k', topic='old', data='unused',
                inputMappings={'topic': '${input.topic}', 'message': '${input.body}',
                               'partitionId': '${input.partition}'})),
            dict(id='Get', name='Get', type='kafka', config=dict(
                operation='get', resourceId='k', topic='orders', partitionIds='3',
                inputMappings={'partition': '${input.partition}', 'offset': '${input.offset}'}))]
        task['transitions'] = [dict(id=str(i), source=a['id'], target=b['id'])
                               for i, (a, b) in enumerate(zip(task['activities'], task['activities'][1:]))]
        body = {'literal': '${input.topic}', 'nested': ['upper("order")', False, 0]}
        payload = dict(topic='orders', body=body, partition=0, offset=0)
        expected = dict(body=body, offset=0)
        # Debug uses the same broker after Run has consumed offset zero.
        check.assert_studio(project, payload, expected, debug_output=dict(body=body, offset=1))
        check.assert_exports(project, payload, expected, test_zip=True)

    def test_messaging_preserves_data_across_providers(self):
        async def run(provider, send, receive):
            runtime = WorkflowRuntime()
            resource = SharedResource(id='broker', name='Broker', type=provider, config={'mode': 'memory'})
            ctx = dict(resources={'broker': resource}, last='fallback', properties={}, vars={}, context={})
            for value in ['${last}', 'upper("literal")', 0, False, {'key': '${last}'}]:
                ctx['input'] = {'body': value}
                for op in (send, receive):
                    cfg = dict(resourceId='broker', destination='events', operation=op)
                    if op == send:
                        cfg['inputMappings'] = {'data': '${input.body}'}
                    result = await runtime.execute(Activity(id=op, name=op, type=provider, config=cfg), ctx)
                actual = result['messages'][0]['data']
                self.assertIs(type(actual), type(value))
                self.assertEqual(actual, value)

        for args in [('pubsub', 'publish', 'pull'), ('jms', 'send_message', 'receive_message'),
                     ('ems', 'queue_sender', 'queue_receiver'), ('kafka', 'send', 'get')]:
            with self.subTest(provider=args[0]):
                asyncio.run(run(*args))

    def test_assignment_limits_before_allocation(self):
        self.assertEqual(kafka_assignment({'partitionIds': '0,2-3;2', 'seekPosition': 'current'}, True),
                         ({0, 2, 3}, -1000))
        self.assertEqual(kafka_assignment({'partition': 0, 'offset': 0}, False), ({0}, 0))
        for cfg in [{'partition': '0-999999999'}, {'partition': '2-1'}, {'partition': '0-5000'},
                    {'offset': -1}, {'offset': 1.5}, {'partition': True}]:
            with self.subTest(cfg=cfg), self.assertRaises(MinaFault):
                kafka_assignment(cfg, False, 2)

    def test_amqp_queue_isolation_and_unconfirmed_release(self):
        async def run():
            runtime = WorkflowRuntime()
            resources = {k: SharedResource(id=k, name=k, type='amqp', config={'mode': 'memory'})
                         for k in ('one', 'two')}
            scope = set()
            ctx = dict(resources=resources, last={}, input={}, properties={}, vars={}, context={},
                       _deliveryScope=scope)

            async def execute(key, op, mode='auto'):
                cfg = dict(resourceId=key, queueName='same', operation=op, body='hello', acknowledgeMode=mode)
                return await runtime.execute(Activity(id=op, name=op, type='amqp', config=cfg), ctx)

            await execute('one', 'send')
            self.assertFalse((await execute('two', 'get'))['received'])
            first = await execute('one', 'get', 'Client')
            self.assertEqual(scope, {first['ackId']})
            await runtime.release_delivery_scope(scope)
            self.assertFalse(runtime.acknowledgements)
            second = await execute('one', 'get')
            self.assertEqual(second['messageId'], first['messageId'])
            self.assertNotIn('ackId', second)
            self.assertFalse((await execute('one', 'get'))['received'])

        asyncio.run(run())
