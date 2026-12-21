import asyncio
import unittest
from decimal import Decimal

from app import signals, yaml_documents
from app.raw_python import NEW_PROTOCOL_MODULES, SUPPORTED


class YamlDocuments(unittest.TestCase):
    def test_parse_and_render_round_trip(self):
        text = 'order:\n  id: 42\n  items:\n  - sku: A\n    qty: 2\n  shipped: 2026-01-05\n'
        parsed = yaml_documents.execute('yaml_parse', {}, text)
        self.assertEqual(parsed['documentCount'], 1)
        self.assertEqual(parsed['data']['order']['items'][0], {'sku': 'A', 'qty': 2})
        self.assertEqual(parsed['data']['order']['shipped'], '2026-01-05')
        rendered = yaml_documents.execute('yaml_render', {}, parsed['data'])
        self.assertEqual(yaml_documents.execute('yaml_parse', {'yamlText': rendered['text']}, None)['data'], parsed['data'])

    def test_multi_document_and_options(self):
        parsed = yaml_documents.execute('yaml_parse', {'yamlMultiDocument': 'true'}, b'a: 1\n---\nb: 2\n')
        self.assertEqual(parsed, {'data': [{'a': 1}, {'b': 2}], 'documentCount': 2})
        text = yaml_documents.execute('yaml_render', {'yamlMultiDocument': True, 'yamlSortKeys': True},
                                      [{'b': 1, 'a': Decimal('1.50')}, {'c': 'é'}])['text']
        self.assertTrue(text.startswith('---\na: 1.50\nb: 1\n'))
        self.assertIn('c: é', text)

    def test_unsafe_tags_and_bad_yaml_are_faults(self):
        with self.assertRaises(yaml_documents.YamlFault) as caught:
            yaml_documents.execute('yaml_parse', {}, '!!python/object/apply:os.system ["echo hi"]')
        self.assertEqual(caught.exception.fault_type, 'YAML_PARSE')
        with self.assertRaises(yaml_documents.YamlFault) as caught:
            yaml_documents.execute('yaml_parse', {}, 'a: [1, 2\nb: 3')
        self.assertIn('line', caught.exception.details)
        with self.assertRaises(yaml_documents.YamlFault):
            yaml_documents.execute('yaml_render', {'yamlIndent': 12}, {'a': 1})

    def test_engine_links_new_modules(self):
        for operation, module in NEW_PROTOCOL_MODULES.items():
            self.assertIn(('basic', operation), SUPPORTED)
        self.assertEqual(NEW_PROTOCOL_MODULES['yaml_parse'], 'yaml_documents')


class Signals(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        signals.reset()

    async def test_wait_receives_later_notification(self):
        waiter = asyncio.create_task(signals.execute('signal_wait', {'signalKey': 'order-1', 'timeoutSeconds': 5}, None))
        await asyncio.sleep(0.05)
        sent = await signals.execute('signal_notify', {'signalKey': 'order-1'}, {'paid': True})
        self.assertEqual((sent['delivered'], sent['stored']), (1, False))
        received = await waiter
        self.assertEqual(received['message'], {'paid': True})
        self.assertEqual(received['signalKey'], 'order-1')

    async def test_notification_before_wait_is_kept(self):
        sent = await signals.execute('signal_notify', {'signalKey': 7, 'message': 'early'}, None)
        self.assertTrue(sent['stored'])
        received = await signals.execute('signal_wait', {'signalKey': '7', 'timeoutSeconds': 1}, None)
        self.assertEqual(received['message'], 'early')

    async def test_retain_zero_drops_and_timeout_faults(self):
        await signals.execute('signal_notify', {'signalKey': 'k', 'retainSeconds': 0}, 'gone')
        with self.assertRaises(signals.SignalFault) as caught:
            await signals.execute('signal_wait', {'signalKey': 'k', 'timeoutSeconds': 0.1}, None)
        self.assertEqual(caught.exception.fault_type, 'SIGNAL_TIMEOUT')

    async def test_scope_and_broadcast(self):
        a = asyncio.create_task(signals.execute('signal_wait', {'signalKey': 'k', '_patternScope': ['p1', 'dev', None], 'timeoutSeconds': 2}, None))
        b = asyncio.create_task(signals.execute('signal_wait', {'signalKey': 'k', '_patternScope': ['p1', 'dev', None], 'timeoutSeconds': 2}, None))
        other = asyncio.create_task(signals.execute('signal_wait', {'signalKey': 'k', '_patternScope': ['p2', 'dev', None], 'timeoutSeconds': 0.3}, None))
        await asyncio.sleep(0.05)
        sent = await signals.execute('signal_notify', {'signalKey': 'k', '_patternScope': ['p1', 'dev', None], 'broadcast': 'true'}, 'go')
        self.assertEqual(sent['delivered'], 2)
        self.assertEqual([(await a)['message'], (await b)['message']], ['go', 'go'])
        with self.assertRaises(signals.SignalFault):
            await other

    async def test_invalid_key(self):
        with self.assertRaises(signals.SignalFault) as caught:
            await signals.execute('signal_notify', {'signalKey': '  '}, None)
        self.assertEqual(caught.exception.fault_type, 'SIGNAL_CONFIG')


if __name__ == '__main__':
    unittest.main()
