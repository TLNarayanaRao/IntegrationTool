"""JBoss MQ: JMS connections with a JBoss provider preset (send and receive)."""
import asyncio
import unittest
from unittest.mock import patch

from app.faults import MinaFault
from app.java_bridge import JBOSS_PROVIDERS, is_jboss, jboss_config, jms_values
from app.models import SharedResource
from app.runtime import WorkflowRuntime

WILDFLY = 'JBoss EAP 7/8 or WildFly (ActiveMQ Artemis)'


def context(config):
    return {'resources': {'c': SharedResource(id='c', name='JBoss', type='jms', config=config)}, 'last': {}, 'input': {},
            'properties': {}, 'vars': {}, 'context': {}, 'activities': {}, 'tasks': {}, 'logs': []}


class JbossPresetTests(unittest.TestCase):
    def test_every_provider_fills_the_naming_settings(self):
        for provider, preset in JBOSS_PROVIDERS.items():
            config = jboss_config({'provider': provider})
            self.assertEqual(config['connectionFactoryType'], 'JNDI')
            for key, value in preset.items():
                self.assertEqual(config[key], value, (provider, key))
            self.assertTrue(is_jboss({'provider': provider}))

    def test_typed_values_are_kept_and_other_providers_are_untouched(self):
        config = jboss_config({'provider': WILDFLY, 'jndiProviderUrl': 'http-remoting://jboss-qa:8080',
                               'connectionFactory': 'java:jboss/exported/jms/QaFactory'})
        self.assertEqual(config['jndiProviderUrl'], 'http-remoting://jboss-qa:8080')
        self.assertEqual(config['connectionFactory'], 'java:jboss/exported/jms/QaFactory')
        generic = {'provider': 'Generic JMS 2.0', 'serverUrl': 'tcp://broker:61616'}
        self.assertIs(jboss_config(generic), generic)
        self.assertFalse(is_jboss(generic))
        self.assertEqual(jms_values(generic)['jndiEnabled'], 'false')

    def test_application_user_signs_in_to_naming_and_messaging(self):
        values = jms_values({'provider': WILDFLY, 'username': 'app-user', 'password': 'test-only'})
        self.assertEqual(values['jndiEnabled'], 'true')
        self.assertEqual((values['jndiUsername'], values['jndiPassword']), ('app-user', 'test-only'))
        self.assertEqual((values['username'], values['password']), ('app-user', 'test-only'))
        # A separate naming identity is used as given.
        values = jms_values({'provider': WILDFLY, 'username': 'app-user', 'jndiUsername': 'naming', 'jndiPassword': 'x'})
        self.assertEqual((values['jndiUsername'], values['jndiPassword']), ('naming', 'x'))


class JbossRuntimeTests(unittest.TestCase):
    def test_send_receive_and_request_reply_use_the_jboss_connection(self):
        async def exercise():
            config = {'provider': WILDFLY, 'jndiProviderUrl': 'http-remoting://jboss-qa:8080', 'username': 'app', 'password': 'test-only'}
            with patch('app.runtime.execute_jms', return_value={'published': True, 'messageId': 'm1'}) as send:
                await WorkflowRuntime().messaging('jms', {'resourceId': 'c', 'operation': 'send_message', 'destination': 'jms/queue/Orders',
                                                          'message': 'hello', 'variant': 'jboss'}, context(config))
                rcfg, operation, destination = send.call_args.args[:3]
                self.assertEqual((operation, destination), ('send', 'jms/queue/Orders'))
                self.assertEqual(rcfg['connectionFactoryType'], 'JNDI')
                self.assertEqual(rcfg['jndiContextFactory'], JBOSS_PROVIDERS[WILDFLY]['jndiContextFactory'])
                self.assertEqual(rcfg['connectionFactory'], 'jms/RemoteConnectionFactory')
                self.assertEqual(rcfg['jndiProviderUrl'], 'http-remoting://jboss-qa:8080')
            with patch('app.runtime.execute_jms', return_value={'received': True, 'body': '{"id": 7}', 'messages': [{'body': '{"id": 7}'}]}) as receive:
                await WorkflowRuntime().messaging('jms', {'resourceId': 'c', 'operation': 'get_queue_message', 'destination': 'Orders',
                                                          'maxMessages': 5}, context(config))
                self.assertEqual(receive.call_args.args[1], 'receive')
                self.assertEqual(receive.call_args.args[0]['connectionFactoryType'], 'JNDI')
            with patch('app.runtime.execute_jms', return_value={'received': True, 'body': '{"ok": true}'}) as request:
                output = await WorkflowRuntime().messaging('jms', {'resourceId': 'c', 'operation': 'request_reply', 'destination': 'Orders',
                                                                   'message': 'ping'}, context(config))
                self.assertEqual(request.call_args.args[1], 'request')
                self.assertEqual(output['body'], {'ok': True})
        asyncio.run(exercise())

    def test_blank_naming_url_still_fails_clearly(self):
        async def exercise():
            with patch('app.java_bridge.JBOSS_PROVIDERS', {WILDFLY: {**JBOSS_PROVIDERS[WILDFLY], 'jndiProviderUrl': ''}}):
                with self.assertRaises(MinaFault) as raised:
                    await WorkflowRuntime().messaging('jms', {'resourceId': 'c', 'operation': 'send_message', 'destination': 'Orders'},
                                                      context({'provider': WILDFLY}))
            self.assertIn('JNDI provider URL', str(raised.exception))
        asyncio.run(exercise())


class JbossConnectionTestEndpointTests(unittest.TestCase):
    def test_connection_test_needs_no_jms_url_or_credentials(self):
        from app import main
        resource = SharedResource(id='c', name='JBoss', type='jms', config={'provider': WILDFLY})
        with patch.object(main, 'test_jms', return_value={'ok': True}) as tested:
            result = asyncio.run(main.test_connection(resource))
        self.assertTrue(result['ok'], result)
        self.assertIn('JBoss MQ connection succeeded', result['message'])
        self.assertEqual(tested.call_args.args[0]['jndiContextFactory'], JBOSS_PROVIDERS[WILDFLY]['jndiContextFactory'])

    def test_missing_client_jar_names_the_jboss_jar(self):
        from app import main
        from app.java_bridge import JavaBridgeError
        for provider, jar in ((WILDFLY, 'bin/client/jboss-client.jar'), ('JBoss AS 4/5 (JBoss MQ)', 'client/jbossall-client.jar')):
            resource = SharedResource(id='c', name='JBoss', type='jms', config={'provider': provider})
            with patch.object(main, 'test_jms', side_effect=JavaBridgeError('No vendor JARs were found for jms')):
                result = asyncio.run(main.test_connection(resource))
            self.assertFalse(result['ok'])
            self.assertTrue(result['message'].startswith('JBoss MQ connection failed: No vendor JARs'), result['message'])
            self.assertIn(jar, result['message'])

    def test_generic_jms_still_requires_its_url_and_credentials(self):
        from app import main
        resource = SharedResource(id='c', name='JMS', type='jms', config={'provider': 'Generic JMS 2.0'})
        with patch.object(main, 'test_jms') as tested:
            result = asyncio.run(main.test_connection(resource))
        self.assertFalse(result['ok'])
        self.assertIn('JMS connection URL', result['message'])
        tested.assert_not_called()


class JbossAiBuildTests(unittest.TestCase):
    def test_requirement_names_the_jboss_version(self):
        from app.ai_autonomy import jboss_provider
        self.assertIsNone(jboss_provider('send orders to the activemq queue'))
        self.assertEqual(jboss_provider('publish to the wildfly queue orders'), WILDFLY)
        self.assertEqual(jboss_provider('read from jboss eap 7 queue'), WILDFLY)
        self.assertEqual(jboss_provider('send to the hornetq queue on jboss'), 'JBoss EAP 6 (HornetQ)')
        self.assertEqual(jboss_provider('legacy jboss mq queue on jboss 4'), 'JBoss AS 4/5 (JBoss MQ)')

    def test_hardening_makes_a_jboss_connection_and_jboss_activities(self):
        from app.ai_autonomy import Ledger, _connection_steps

        class State:
            owned_resources = {'ai-jms-connection'}
            project = {'properties': {'LOCAL': []},
                       'resources': [{'id': 'ai-jms-connection', 'type': 'jms', 'config': {}}],
                       'tasks': [{'name': 'T', 'activities': [{'id': 'a', 'type': 'jms', 'config': {'resourceId': 'ai-jms-connection', 'operation': 'send_message'}},
                                                              {'id': 'b', 'type': 'log', 'config': {}}]}]}
        state = State()
        _connection_steps(state, 'Send each order to the WildFly queue Orders.', Ledger(), [])
        config = state.project['resources'][0]['config']
        self.assertEqual(config['provider'], WILDFLY)
        self.assertEqual(config['connectionFactoryType'], 'JNDI')
        self.assertEqual(set(config), {'provider', 'connectionFactoryType', 'jndiProviderUrl', 'username', 'password'})
        self.assertTrue(config['jndiProviderUrl'].startswith('${properties.'))
        self.assertEqual(state.project['tasks'][0]['activities'][0]['config']['variant'], 'jboss')
        self.assertNotIn('variant', state.project['tasks'][0]['activities'][1]['config'])
        keys = {row['key']: row['data_type'] for row in state.project['properties']['LOCAL']}
        self.assertEqual(sorted(keys.values()), ['password', 'string', 'string'])

    def test_deployment_summary_shows_the_naming_url(self):
        from app.main import _connector_endpoint
        summary = _connector_endpoint('jms', {'provider': WILDFLY, 'serverUrl': 'tcp://localhost:61613', 'jndiProviderUrl': 'http-remoting://jboss-qa:8080', 'password': 'x'})
        self.assertEqual(summary, {'protocol': 'jboss-mq', 'provider': WILDFLY, 'url': 'http-remoting://jboss-qa:8080', 'connectionFactory': 'jms/RemoteConnectionFactory'})
        self.assertEqual(_connector_endpoint('jms', {'connectionFactoryType': 'JNDI', 'jndiProviderUrl': 'ldap://n', 'connectionFactory': 'CF'})['url'], 'ldap://n')
        self.assertEqual(_connector_endpoint('jms', {'serverUrl': 'tcp://b:61616'})['url'], 'tcp://b:61616')


if __name__ == '__main__':
    unittest.main()
