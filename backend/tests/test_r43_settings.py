"""Settings that Studio offers and the engine did not use: AMQP sessions, retries and acknowledgement, SAP overrides, Kafka Get."""
import asyncio
import sys
import types
import unittest
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app import amqp
from app.models import Activity, Project, SharedResource
from app.runtime import WorkflowRuntime
from app.sap import SapAdapter, sap_settings
from tests.test_r34_kafka_pubsub import GET, KafkaTests, Producer, RuntimeCase, job, pubsub_fixture

try:
    import azure.servicebus as servicebus
except ImportError:
    servicebus = None

AZURE = {'brokerType': 'AzureSB-1-0'}


class OperationTimeoutError(Exception):
    pass


class MessageLockLostError(Exception):
    pass


@unittest.skipIf(servicebus is None, 'azure-servicebus is not installed')
class AzureTests(unittest.TestCase):
    def receiver(self, **behaviour):
        receiver = MagicMock(**behaviour)
        receiver.__enter__.return_value = receiver
        receiver.receive_messages.return_value = [SimpleNamespace(
            application_properties={}, message_id='m', expires_at_utc=None, content_type=None, correlation_id=None,
            subject=None, session_id='s1', delivery_count=1, lock_token='lock')]
        return receiver

    def get(self, receiver, **activity):
        client, self.options = MagicMock(), {}
        client.get_queue_receiver.side_effect = lambda **options: self.options.update(options) or receiver

        @contextmanager
        def connect(_config):
            yield client
        with patch.object(amqp, '_azure_client', connect):
            return amqp.get(AZURE, {'queueName': 'q', **activity})

    def send(self, **activity):
        sender, client = MagicMock(), MagicMock()
        for item in (sender, client):
            item.__enter__.return_value = item
        client.get_queue_sender.return_value = sender
        with patch.object(amqp, '_azure_client', return_value=client):
            amqp.send(AZURE, {'queueName': 'q', 'body': 'x', **activity})
        return sender.send_messages.call_args.args[0]

    def test_a_receiver_without_sessions_names_none(self):
        self.get(self.receiver())
        self.assertNotIn('session_id', self.options)

    def test_the_next_free_session_is_read(self):
        message, _ = self.get(self.receiver(), sessionEnabled=True, receiveType='FirstAvailableSession', receiveTimeoutSeconds=3)
        self.assertEqual((self.options['session_id'], self.options['max_wait_time']), (servicebus.NEXT_AVAILABLE_SESSION, 3.0))
        self.assertEqual(message['MessageProperties']['sessionId'], 's1')

    def test_a_specific_session_is_read(self):
        self.get(self.receiver(), sessionEnabled='true', receiveType='SpecificSession', sessionId='order-7')
        self.assertEqual(self.options['session_id'], 'order-7')
        with self.assertRaisesRegex(amqp.AmqpAdapterError, 'session ID'):
            self.get(self.receiver(), sessionEnabled=True, receiveType='SpecificSession')

    def test_no_session_with_a_message_is_no_error(self):
        receiver = self.receiver()
        receiver.__enter__.side_effect = OperationTimeoutError('no session')
        self.assertEqual(self.get(receiver, sessionEnabled=True), (None, None))
        with self.assertRaisesRegex(amqp.AmqpAdapterError, 'no session'):  # without sessions a timeout is a failure
            self.get(receiver)

    def test_a_sent_message_has_its_session_and_lifetime(self):
        message = self.send(sessionID='order-7', expiration=2000)
        self.assertEqual((message.session_id, message.time_to_live), ('order-7', timedelta(seconds=2)))
        message = self.send(expiration=0)
        self.assertEqual((message.session_id, message.time_to_live), (None, None))

    def test_dead_letter_tries_again_while_allowed(self):
        retry = {'maxAttempts': 3, 'totalTimeoutSeconds': 5, 'backoffTimeMsec': 1}
        for failures, settings, calls, works in (([OSError(), OSError(), None], retry, 3, True), ([OSError()] * 3, retry, 3, False),
                                                 ([OSError()], None, 1, False), ([MessageLockLostError()], retry, 1, False),
                                                 ([OSError()] * 3, {**retry, 'backoffTimeMsec': 9000}, 1, False)):
            with self.subTest(failures=failures, settings=settings):
                receiver = self.receiver()
                receiver.dead_letter_message.side_effect = failures
                _, settle = self.get(receiver, acknowledgeMode='Client')
                try:
                    settle(True, reason='bad', retry=settings)
                    self.assertTrue(works)
                except (OSError, MessageLockLostError):
                    self.assertFalse(works)
                self.assertEqual(receiver.dead_letter_message.call_count, calls)
                receiver.__exit__.assert_called_once()

    def test_the_lock_is_extended_until_the_message_is_settled(self):
        renewer = MagicMock()
        message = object.__new__(servicebus.ServiceBusReceivedMessage)
        with patch.object(servicebus, 'AutoLockRenewer', return_value=renewer):
            receiver = object()
            self.assertIs(amqp._keep_locked(receiver, message, False), renewer)
            self.assertIsNone(amqp._keep_locked(receiver, 'a double', False))
        renewer.register.assert_called_once_with(receiver, message)


class DurableSubscriptionTests(unittest.TestCase):
    """AMQP 1.0 through a double: the Proton library is not installed everywhere."""
    def get(self, **activity):
        proton, utils, reactor = types.ModuleType('proton'), types.ModuleType('proton.utils'), types.ModuleType('proton.reactor')
        proton.Timeout = type('Timeout', (Exception,), {})
        connection = MagicMock()
        connection.create_receiver.return_value.receive.side_effect = proton.Timeout()
        utils.BlockingConnection = MagicMock(return_value=connection)
        reactor.Container, reactor.DurableSubscription = SimpleNamespace, type('DurableSubscription', (), {})
        with patch.dict(sys.modules, {'proton': proton, 'proton.utils': utils, 'proton.reactor': reactor}):
            self.assertEqual(amqp.get({'brokerType': 'Artemis', 'hostPort': 'h:5672'}, {'entityType': 'Topic', 'entityName': 'news', **activity}), (None, None))
        return utils.BlockingConnection.call_args.kwargs, connection.create_receiver.call_args.kwargs, reactor.DurableSubscription

    def test_a_durable_subscription_has_a_fixed_identity(self):
        connection, receiver, option = self.get(durableSubscription=True, subscriptionName='billing')
        self.assertEqual((connection['container'].container_id, receiver['name']), ('mina-billing', 'billing'))
        self.assertIsInstance(receiver['options'], option)

    def test_other_receivers_are_unchanged(self):
        for activity in ({}, {'subscriptionName': 'billing'}, {'durableSubscription': True, 'entityType': 'Queue'}):
            connection, receiver, _ = self.get(**activity)
            self.assertNotIn('container', connection)
            self.assertEqual(set(receiver), {'credit'})


class AmqpAfterJobTests(RuntimeCase):
    """The message that starts a job waits for that job."""
    async def start(self, acknowledge, fails):
        step = {'id': 'x', 'name': 'X', 'type': 'throw', 'config': {'message': 'no'}} if fails else {'id': 'x', 'name': 'X', 'type': 'end', 'config': {}}
        project = Project.model_validate({'id': 'p', 'name': 'p', 'resources': [{'id': 'q', 'name': 'Q', 'type': 'amqp', 'config': {'mode': 'memory'}}],
            'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'transitions': [{'id': 't', 'source': 'r', 'target': 'x'}], 'activities': [
                {'id': 'r', 'name': 'R', 'type': 'amqp', 'config': {'operation': 'receive', 'resourceId': 'q', 'queueName': 'orders', 'acknowledgeMode': acknowledge}}, step]}]})
        resources = {item.id: item for item in project.resources}
        send = Activity(id='s', name='S', type='amqp', position={'x': 0, 'y': 0}, config={'operation': 'send', 'resourceId': 'q', 'queueName': 'orders', 'body': 'order-1'})
        await self.runtime.execute(send, {'resources': resources, 'project': project, 'last': {}, 'input': {}, 'vars': {}, 'properties': {}, 'context': {'environment': 'local'}, 'logs': []})
        result = await self.runtime.run(project.tasks[0], {}, resources, {}, None, project, environment='local')
        self.assertEqual(self.runtime.acknowledgements, {})
        return result.status, sum(len(items) for key, items in self.runtime.messages.items() if key.startswith('amqp:'))

    async def test_a_failed_job_gets_the_message_again(self):
        self.assertEqual(await self.start('After job succeeds', True), ('failed', 1))

    async def test_a_successful_job_confirms_the_message(self):
        self.assertEqual(await self.start('After job succeeds', False), ('completed', 0))

    async def test_auto_still_acknowledges_on_receipt(self):
        self.assertEqual(await self.start('Auto', True), ('failed', 0))


class SapOverrideTests(unittest.TestCase):
    CONNECTION = {'mode': 'jco', 'programId': 'PROG', 'gatewayHost': 'gw', 'gatewayService': 'sapgw00', 'maximumConnections': 4, 'extensionType': 'Z1'}

    def test_a_cleared_listener_override_keeps_the_connection(self):
        blank = {'operation': 'rfc_bapi_listener', 'functionName': 'Z', 'resourceId': 's', 'programId': '', 'gatewayHost': '', 'gatewayService': None, 'maximumConnections': ''}
        activity = Activity(id='a', name='A', type='sap', position={'x': 0, 'y': 0}, config=blank)
        resource = SharedResource(id='s', type='sap', name='S', config=self.CONNECTION)
        config = WorkflowRuntime().resolve_activity_config(activity, {'resources': {'s': resource}, 'last': {}, 'input': {}, 'vars': {}, 'properties': {}, 'context': {}})
        self.assertEqual([config[key] for key in ('programId', 'gatewayHost', 'gatewayService', 'maximumConnections')], ['PROG', 'gw', 'sapgw00', 4])
        # Stop finds the listener that receive started.
        self.assertEqual(SapAdapter._listener_key(config), SapAdapter._listener_key(sap_settings(self.CONNECTION, blank)))

    def test_a_filled_override_and_other_blank_settings_win(self):
        merged = sap_settings(self.CONNECTION, {'programId': 'OTHER', 'extensionType': ''})
        self.assertEqual((merged['programId'], merged['extensionType'], merged['gatewayHost']), ('OTHER', '', 'gw'))


@unittest.skipIf(Producer is None, 'confluent-kafka is not installed')
class KafkaGetTests(RuntimeCase):
    cluster = KafkaTests.cluster

    async def test_an_unreachable_broker_is_not_an_empty_topic(self):
        connection = {'bootstrapServers': '127.0.0.1:1'}
        answers = await asyncio.gather(*(job(self.runtime, 'kafka', connection, 'get', {**GET, 'timeout': 1, 'assignmentTimeout': 1, **extra})
                                         for extra in ({}, {'assignCustomPartition': True, 'partitionIds': '0'})))
        for status, message in answers:
            self.assertEqual(status, 'failed')
            self.assertIn('No Kafka broker answers', message)

    async def test_cleared_numbers_use_their_defaults_and_an_empty_topic_is_fine(self):
        _, connection, _ = self.cluster(b'order-1')
        config = {**GET, 'timeout': '', 'maxMessages': ''}
        self.assertEqual((await job(self.runtime, 'kafka', connection, 'get', config))[1]['count'], 1)
        for extra in ({}, {'assignCustomPartition': True, 'partitionIds': '0', 'seekPosition': 'end'}):
            status, output = await job(self.runtime, 'kafka', connection, 'get', {**config, **extra})
            self.assertEqual((status, output and output['count']), ('completed', 0))

    async def test_cleared_producer_retries_are_the_default(self):
        _, connection, _ = self.cluster()
        seen, real = [], self.runtime._publisher
        with patch.object(self.runtime, '_publisher', lambda kind, config, create: seen.append(config['retries']) or real(kind, config, create)):
            for retries in ('', 0, 5):
                await job(self.runtime, 'kafka', connection, 'send', {'topic': 'orders', 'message': 'x', 'retries': retries, 'waitForDelivery': True})
        self.assertEqual(seen, [3, 0, 5])


@unittest.skipIf(pubsub_fixture is None, 'google-cloud-pubsub is not installed')
class PubSubOrderingTests(RuntimeCase):
    async def test_a_mapped_ordering_key_reaches_the_message(self):
        server = pubsub_fixture.Server(10)
        self.addCleanup(server.srv.stop, 0)
        status, output = await job(self.runtime, 'pubsub', pubsub_fixture.conn(server), 'publish', {
            'topic': 't', 'waitForDelivery': True, 'publishTimeout': 5, 'orderingKey': '', 'inputMappings': {'data': '"x"', 'orderingKey': '"order-7"'}})
        self.assertEqual((status, server.published and server.published[0][2]), ('completed', 'order-7'), output)



class SnowflakeLoadOptionTests(unittest.TestCase):
    def copy(self, options, **config):
        from app.snowflake import execute
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.description = None
        with patch('app.snowflake.connect', return_value=connection):
            execute({}, {'operation': 'bulk_load', 'tableName': 'T', 'stageType': 'AmazonS3', 'namedStage': 'S', 'loadOptions': options, **config}, [])
        return next(call.args[0] for call in cursor.execute.call_args_list if call.args[0].startswith('COPY'))

    def test_load_options_reach_the_copy_statement(self):
        plain = self.copy(None)
        self.assertIn('FILE_FORMAT=(TYPE=CSV SKIP_HEADER=1)', plain)
        for options in ({}, '', '{}'):
            self.assertEqual(self.copy(options), plain)
        sql = self.copy({'force': True, 'SIZE_LIMIT': 10, 'match_by_column_name': 'case_insensitive', 'FIELD_DELIMITER': "'|\\", 'SKIP_HEADER': '2', 'NULL_IF': ['', 'NULL']})
        self.assertIn("FILE_FORMAT=(TYPE=CSV FIELD_DELIMITER='\'\'|\\\\' SKIP_HEADER=2 NULL_IF=('', 'NULL'))", sql)
        self.assertTrue(sql.endswith('PURGE=FALSE FORCE=TRUE SIZE_LIMIT=10 MATCH_BY_COLUMN_NAME=CASE_INSENSITIVE'), sql)
        self.assertEqual(self.copy('{"FORCE": "false"}'), plain + ' FORCE=FALSE')

    def test_wrong_load_options_are_refused(self):
        from app.snowflake import SnowflakeAdapterError
        for options, message in (({'ON_ERROR': 'CONTINUE'}, 'not supported'), ({"FORCE=TRUE) --": 1}, 'not supported'), ({'FORCE': 'maybe'}, 'true or false'),
                                 ({'SIZE_LIMIT': '1; drop'}, 'whole number'), ({'MATCH_BY_COLUMN_NAME': 'x'}, 'one of'), ([1], 'must be an object'), ('x', 'must be an object')):
            with self.subTest(options=options), self.assertRaisesRegex(SnowflakeAdapterError, message):
                self.copy(options)
        with self.assertRaisesRegex(SnowflakeAdapterError, 'describes a file'):
            self.copy({'FIELD_DELIMITER': '|'}, stageType='UserStage')


class ClearedNumberTests(unittest.TestCase):
    def test_a_stream_uses_its_defaults(self):
        import tempfile
        from pathlib import Path
        from app.transform_stream import execute_file
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, 'in.jsonl'), Path(folder, 'out.jsonl')
            source.write_text('{"a":1}\n{"a":2}\n', encoding='utf-8')
            config = {'streamInputFile': str(source), 'streamOutputFile': str(target), 'streamMaxRecordBytes': '', 'streamTimeoutSeconds': '', 'streamMaxRecords': ''}
            execute_file(config, lambda item: item)
            self.assertEqual(len(target.read_text(encoding='utf-8').splitlines()), 2)
            for name in ('streamTimeoutSeconds', 'streamMaxRecords'):
                with self.assertRaisesRegex(ValueError, 'Positive'):
                    execute_file({**config, name: 0}, lambda item: item)



class FileInfoTests(unittest.TestCase):
    def test_the_location_is_the_folder_that_holds_the_entry(self):
        import os
        import subprocess
        import tempfile
        from pathlib import Path
        from app.file_operations import _file_info
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / 'real' / 'deep').mkdir(parents=True)
            (root / 'links').mkdir()
            (root / 'real' / 'deep' / 'a.txt').write_text('x', encoding='utf-8')
            link = root / 'links' / 'deep'
            if os.name == 'nt':
                subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(root / 'real' / 'deep')], check=True, capture_output=True)
            else:
                link.symlink_to(root / 'real' / 'deep')
            for item in (root / 'real' / 'deep' / 'a.txt', link, link / 'a.txt', root / 'real' / 'deep', root / 'real' / '..', Path(root.anchor)):
                info = _file_info(item, item)
                self.assertEqual((info['fullName'], info['location']), (str(item.resolve()), str(item.parent.resolve())), item)


if __name__ == '__main__':
    unittest.main()
