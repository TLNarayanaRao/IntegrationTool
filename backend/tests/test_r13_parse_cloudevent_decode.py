"""R13 parse audit: Parse CloudEvent and AsyncAPI validation regressions."""
import json
import unittest
from decimal import Decimal

from app.event_contracts import EventContractError, execute

EVENT = {'specversion': '1.0', 'id': '1', 'type': 'order.created', 'source': '/orders',
         'data': {'amount': 12345678901234567.89}}
TEXT = '{"specversion":"1.0","id":"1","type":"order.created","source":"/orders","data":{"amount":12345678901234567.89,"rate":0.5}}'

ASYNCAPI = json.dumps({
    'asyncapi': '3.0.0', 'info': {'title': 'Orders', 'version': '1'},
    'channels': {'orders': {'address': 'orders', 'messages': {'created': {'payload': {
        'type': 'object', 'required': ['id'], 'properties': {'id': {'type': 'string'}}}}}}},
    'operations': {'publish': {'action': 'send', 'channel': {'$ref': '#/channels/orders'}}},
})


class CloudEventDecode(unittest.TestCase):
    def test_bom_text_matches_bom_bytes(self):
        self.assertEqual(execute('cloudevent_decode', {}, '\ufeff' + TEXT),
                         execute('cloudevent_decode', {}, ('\ufeff' + TEXT).encode('utf-8')))

    def test_decimal_amounts_are_not_rounded(self):
        data = execute('cloudevent_decode', {}, TEXT)['data']
        self.assertEqual(data['amount'], Decimal('12345678901234567.89'))
        self.assertEqual(data['rate'], 0.5)
        self.assertIsInstance(data['rate'], float)

    def test_malformed_json_is_a_validation_fault_with_position(self):
        with self.assertRaises(EventContractError) as caught:
            execute('cloudevent_decode', {}, TEXT[:-2])
        self.assertEqual(caught.exception.fault_type, 'VALIDATION')
        self.assertIn('column', str(caught.exception))
        with self.assertRaisesRegex(EventContractError, 'Invalid JSON number'):
            execute('cloudevent_decode', {}, TEXT.replace('0.5', 'NaN'))

    def test_asyncapi_failure_names_schema_errors(self):
        config = {'asyncApiDocument': ASYNCAPI, 'operationId': 'publish'}
        self.assertEqual(execute('asyncapi_validate', config, {'id': 'a'}), {'id': 'a'})
        with self.assertRaises(EventContractError) as caught:
            execute('asyncapi_validate', config, {'id': 5})
        self.assertIn('failed the selected AsyncAPI message schema: ', str(caught.exception))
        self.assertIn("5 is not of type 'string'", str(caught.exception))


if __name__ == '__main__':
    unittest.main()
