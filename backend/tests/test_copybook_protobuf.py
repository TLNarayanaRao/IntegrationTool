"""COBOL copybook records, Protocol Buffers and gRPC activities."""
import base64
import unittest
from concurrent import futures

from app import copybook, protobuf_grpc
from app.raw_python import NEW_PROTOCOL_MODULES, SUPPORTED

CUSTOMER = """
      * Customer master record
       01  CUSTOMER-RECORD.
           05  CUST-ID            PIC 9(6).
           05  CUST-NAME          PIC X(10).
           05  BALANCE            PIC S9(5)V99 COMP-3.
           05  CREDIT-LIMIT       PIC 9(7)V99.
           05  VISITS             PIC S9(4) COMP.
           05  STATUS-CODE        PIC X.
               88  ACTIVE         VALUE 'A'.
               88  CLOSED         VALUE 'C' 'X'.
           05  FILLER             PIC X(2).
           05  ADJUSTMENT         PIC S9(3) SIGN LEADING SEPARATE.
"""


def b64(data):
    return base64.b64encode(data).decode()


class Copybooks(unittest.TestCase):
    def test_layout_lengths_and_offsets(self):
        layout = copybook.execute('copybook_layout', {'copybook': CUSTOMER})
        self.assertEqual(layout['recordName'], 'CUSTOMER-RECORD')
        # 6 + 10 + 4 (packed 7 digits) + 9 + 2 (binary) + 1 + 2 + 4 (sign separate)
        self.assertEqual(layout['recordLength'], 38)
        fields = {item['name']: item for item in layout['fields']}
        self.assertEqual((fields['BALANCE']['offset'], fields['BALANCE']['length']), (16, 4))
        self.assertEqual(fields['STATUS-CODE']['conditions'], ['ACTIVE', 'CLOSED'])

    def test_ebcdic_round_trip_with_packed_binary_and_signs(self):
        records = [{'CUST-ID': 42, 'CUST-NAME': 'ACME', 'BALANCE': '-123.45', 'CREDIT-LIMIT': '5000.00',
                    'VISITS': -7, 'STATUS-CODE': 'A', 'ADJUSTMENT': -12},
                   {'CUST-ID': 7, 'CUST-NAME': 'ZED', 'BALANCE': '0.10', 'CREDIT-LIMIT': '1',
                    'VISITS': 3, 'STATUS-CODE': 'X', 'ADJUSTMENT': 5}]
        rendered = copybook.execute('copybook_render', {'copybook': CUSTOMER}, records)
        self.assertEqual(rendered['bytes'], 76)
        data = base64.b64decode(rendered['payload'])
        self.assertEqual(data[:6], '000042'.encode('cp037'))
        self.assertEqual(data[16:20], bytes.fromhex('0012345D'))  # COMP-3 -123.45
        self.assertEqual(data[29:31], (-7).to_bytes(2, 'big', signed=True))
        parsed = copybook.execute('copybook_parse', {'copybook': CUSTOMER}, rendered['payload'])
        first, second = parsed['records']
        self.assertEqual(parsed['recordCount'], 2)
        self.assertEqual(first['CUST-NAME'], 'ACME')
        self.assertEqual(first['BALANCE'], '-123.45')
        self.assertEqual(first['CREDIT-LIMIT'], '5000.00')
        self.assertEqual((first['VISITS'], first['ADJUSTMENT']), (-7, -12))
        self.assertTrue(first['ACTIVE'])
        self.assertFalse(first['CLOSED'])
        self.assertTrue(second['CLOSED'])
        self.assertNotIn('FILLER_33', first)

    def test_overpunched_zoned_decimal_in_ebcdic_and_ascii(self):
        book = '01 R.\n   05 AMOUNT PIC S9(3)V9.\n'
        ebcdic = bytes([0xF1, 0xF2, 0xF3, 0xD4])  # -123.4
        self.assertEqual(copybook.execute('copybook_parse', {'copybook': book}, ebcdic)['records'][0]['AMOUNT'], '-123.4')
        ascii_value = copybook.execute('copybook_parse', {'copybook': book, 'copybookEncoding': 'ascii'}, b'123M')
        self.assertEqual(ascii_value['records'][0]['AMOUNT'], '-123.4')
        rendered = copybook.execute('copybook_render', {'copybook': book, 'copybookEncoding': 'ascii'}, [{'AMOUNT': 12.5}])
        self.assertEqual(base64.b64decode(rendered['payload']), b'012E')

    def test_occurs_depending_on_with_variable_records(self):
        book = """
       01 ORDER-REC.
          05 ORDER-NO     PIC X(4).
          05 LINE-COUNT   PIC 9(2).
          05 ORDER-LINE OCCURS 1 TO 5 TIMES DEPENDING ON LINE-COUNT.
             10 SKU       PIC X(3).
             10 QTY       PIC 9(3) COMP-3.
"""
        records = [{'ORDER-NO': 'A1', 'LINE-COUNT': 2, 'ORDER-LINE': [{'SKU': 'X', 'QTY': 5}, {'SKU': 'Y', 'QTY': 10}]},
                   {'ORDER-NO': 'B2', 'LINE-COUNT': 1, 'ORDER-LINE': [{'SKU': 'Z', 'QTY': 999}]}]
        for record_format in ('fixed', 'rdw'):
            cfg = {'copybook': book, 'copybookRecordFormat': record_format}
            rendered = copybook.execute('copybook_render', cfg, records)
            parsed = copybook.execute('copybook_parse', cfg, rendered['payload'])['records']
            self.assertEqual([len(item['ORDER-LINE']) for item in parsed], [2, 1], record_format)
            self.assertEqual(parsed[1]['ORDER-LINE'][0], {'SKU': 'Z', 'QTY': 999})
        with self.assertRaises(copybook.CopybookFault) as caught:
            copybook.execute('copybook_render', {'copybook': book},
                             [{'ORDER-NO': 'C', 'LINE-COUNT': 3, 'ORDER-LINE': [{'SKU': 'A', 'QTY': 1}]}])
        self.assertIn('LINE-COUNT is 3', str(caught.exception))

    def test_redefines_and_fixed_occurs(self):
        book = """
       01 REC.
          05 KIND        PIC X.
          05 BODY        PIC X(6).
          05 BODY-NUM REDEFINES BODY PIC 9(6).
          05 TOTALS      PIC 9(2) OCCURS 3 TIMES.
"""
        rendered = copybook.execute('copybook_render', {'copybook': book, 'copybookEncoding': 'ascii'},
                                    [{'KIND': 'N', 'BODY-NUM': 1234, 'TOTALS': [1, 2]}])
        self.assertEqual(base64.b64decode(rendered['payload']), b'N001234010200')
        parsed = copybook.execute('copybook_parse', {'copybook': book, 'copybookEncoding': 'ascii'},
                                  rendered['payload'])['records'][0]
        self.assertEqual((parsed['BODY'], parsed['BODY-NUM'], parsed['TOTALS']), ('001234', 1234, [1, 2, 0]))
        text = copybook.execute('copybook_parse', {'copybook': book, 'copybookEncoding': 'ascii'},
                                base64.b64encode(b'TABCDEF010203').decode())['records'][0]
        self.assertIsNone(text['BODY-NUM'])  # A view that does not fit the bytes is empty, not an error.

    def test_text_lines_and_sequence_numbers(self):
        book = ('000100 01 R.                                                            CUST0001\n'
                '000200*   comment line\n'
                '000300    05 CODE PIC X(3).                                              CUST0002\n'
                '000400    05 QTY  PIC 9(2).\n')
        result = copybook.execute('copybook_parse', {'copybook': book, 'copybookEncoding': 'ascii',
                                                     'copybookRecordFormat': 'lines'}, 'ABC12\nXY\n')
        # Editors drop trailing spaces; a blank number reads as not set.
        self.assertEqual(result['records'], [{'CODE': 'ABC', 'QTY': 12}, {'CODE': 'XY', 'QTY': None}])

    def test_clear_faults(self):
        book = '01 R.\n   05 AMOUNT PIC S9(3) COMP-3.\n   05 NAME PIC X(3).\n'
        with self.assertRaises(copybook.CopybookFault) as caught:
            copybook.execute('copybook_parse', {'copybook': book}, bytes.fromhex('123C') + 'AB'.encode('cp037'))
        self.assertIn('Record 1', str(caught.exception))
        self.assertIn('needs 3 bytes but only 2 remain', str(caught.exception))
        with self.assertRaises(copybook.CopybookFault) as caught:
            copybook.execute('copybook_parse', {'copybook': book}, bytes.fromhex('12AA') + 'ABC'.encode('cp037'))
        self.assertIn('AMOUNT', str(caught.exception))
        self.assertIn('not a packed decimal', str(caught.exception))
        lenient = copybook.execute('copybook_parse', {'copybook': book, 'copybookStrictNumbers': False},
                                   bytes.fromhex('12AA') + 'ABC'.encode('cp037'))
        self.assertEqual(lenient['records'][0], {'AMOUNT': None, 'NAME': 'ABC'})
        with self.assertRaises(copybook.CopybookFault) as caught:
            copybook.execute('copybook_render', {'copybook': book}, [{'AMOUNT': 1000}])
        self.assertIn('more than 3 digits', str(caught.exception))
        with self.assertRaises(copybook.CopybookFault) as caught:
            copybook.execute('copybook_render', {'copybook': book}, [{'NAME': 'TOOLONG'}])
        self.assertIn('PIC allows 3', str(caught.exception))
        with self.assertRaises(copybook.CopybookFault) as caught:
            copybook.execute('copybook_layout', {'copybook': '01 R.\n   05 X PIC 9(3) COMP-1.\n'})
        with self.assertRaises(copybook.CopybookFault) as caught:
            copybook.execute('copybook_layout', {'copybook': '01 R.\n   05 X PIC 9(3) SYNC.\n'})
        self.assertIn('SYNCHRONIZED', str(caught.exception))


def _descriptor_set():
    from google.protobuf import descriptor_pb2
    files = descriptor_pb2.FileDescriptorSet()
    proto = files.file.add(name='orders.proto', package='acme.orders.v1', syntax='proto3')
    proto.dependency.append('google/protobuf/timestamp.proto')
    order = proto.message_type.add(name='Order')
    Field = descriptor_pb2.FieldDescriptorProto
    order.field.add(name='order_id', number=1, type=Field.TYPE_STRING, label=Field.LABEL_OPTIONAL)
    order.field.add(name='quantity', number=2, type=Field.TYPE_INT32, label=Field.LABEL_OPTIONAL)
    order.field.add(name='tags', number=3, type=Field.TYPE_STRING, label=Field.LABEL_REPEATED)
    order.field.add(name='status', number=4, type=Field.TYPE_ENUM, type_name='.acme.orders.v1.Status',
                    label=Field.LABEL_OPTIONAL)
    order.field.add(name='created', number=5, type=Field.TYPE_MESSAGE, type_name='.google.protobuf.Timestamp',
                    label=Field.LABEL_OPTIONAL)
    status = proto.enum_type.add(name='Status')
    status.value.add(name='STATUS_UNSPECIFIED', number=0)
    status.value.add(name='SHIPPED', number=1)
    request = proto.message_type.add(name='GetOrderRequest')
    request.field.add(name='order_id', number=1, type=Field.TYPE_STRING, label=Field.LABEL_OPTIONAL)
    service = proto.service.add(name='Orders')
    service.method.add(name='GetOrder', input_type='.acme.orders.v1.GetOrderRequest', output_type='.acme.orders.v1.Order')
    service.method.add(name='ListOrders', input_type='.acme.orders.v1.GetOrderRequest',
                       output_type='.acme.orders.v1.Order', server_streaming=True)
    return b64(files.SerializeToString())


class Protobuf(unittest.TestCase):
    def test_render_and_parse_round_trip_with_well_known_types(self):
        cfg = {'descriptorSet': _descriptor_set(), 'messageType': 'acme.orders.v1.Order'}
        message = {'order_id': 'A-1', 'quantity': 3, 'tags': ['rush', 'gift'], 'status': 'SHIPPED',
                   'created': '2026-01-05T10:00:00Z'}
        rendered = protobuf_grpc.execute('protobuf_render', cfg, message)
        self.assertGreater(rendered['size'], 10)
        parsed = protobuf_grpc.execute('protobuf_parse', cfg, rendered['payload'])
        self.assertEqual(parsed['message'], message)
        numbers = protobuf_grpc.execute('protobuf_parse', {**cfg, 'protobufEnumsAsNumbers': True}, rendered['payload'])
        self.assertEqual(numbers['message']['status'], 1)

    def test_clear_faults(self):
        cfg = {'descriptorSet': _descriptor_set(), 'messageType': 'acme.orders.v1.Order'}
        with self.assertRaises(protobuf_grpc.ProtobufFault) as caught:
            protobuf_grpc.execute('protobuf_render', cfg, {'quantity': 'many'})
        self.assertEqual(caught.exception.fault_type, 'PROTOBUF_RENDER')
        with self.assertRaises(protobuf_grpc.ProtobufFault) as caught:
            protobuf_grpc.execute('protobuf_render', {**cfg, 'messageType': 'acme.Missing'}, {})
        self.assertIn('not in the descriptor set', str(caught.exception))
        with self.assertRaises(protobuf_grpc.ProtobufFault) as caught:
            protobuf_grpc.execute('protobuf_parse', cfg, b64(b'\xff\xff\xff'))
        self.assertEqual(caught.exception.fault_type, 'PROTOBUF_PARSE')
        with self.assertRaises(protobuf_grpc.ProtobufFault):
            protobuf_grpc.execute('protobuf_parse', {'messageType': 'x'}, '')
        self.assertEqual(protobuf_grpc.execute('protobuf_render', {**cfg, 'protobufIgnoreUnknownFields': True},
                                               {'order_id': 'B', 'extra': 1})['size'], 3)


class GrpcCalls(unittest.TestCase):
    def setUp(self):
        import grpc
        from google.protobuf import descriptor_pool  # noqa: F401
        self.cfg = {'descriptorSet': _descriptor_set()}
        pool = protobuf_grpc._pool(self.cfg)
        from google.protobuf import message_factory
        Order = message_factory.GetMessageClass(pool.FindMessageTypeByName('acme.orders.v1.Order'))
        Request = message_factory.GetMessageClass(pool.FindMessageTypeByName('acme.orders.v1.GetOrderRequest'))

        def get_order(request, context):
            metadata = dict(context.invocation_metadata())
            if request.order_id == 'missing':
                context.abort(grpc.StatusCode.NOT_FOUND, 'no such order')
            context.set_trailing_metadata((('x-served-by', 'test'),))
            return Order(order_id=request.order_id, quantity=len(metadata.get('x-tenant', '')))

        def list_orders(request, context):
            for number in range(5):
                yield Order(order_id=f'{request.order_id}-{number}', quantity=number)

        handler = grpc.method_handlers_generic_handler('acme.orders.v1.Orders', {
            'GetOrder': grpc.unary_unary_rpc_method_handler(get_order, Request.FromString, Order.SerializeToString),
            'ListOrders': grpc.unary_stream_rpc_method_handler(list_orders, Request.FromString, Order.SerializeToString),
        })
        self.server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
        self.server.add_generic_rpc_handlers((handler,))
        self.port = self.server.add_insecure_port('127.0.0.1:0')
        self.server.start()
        self.cfg.update(grpcTarget=f'127.0.0.1:{self.port}', grpcUseTls=False, timeoutSeconds=10)

    def tearDown(self):
        self.server.stop(0).wait()

    def test_unary_call_with_metadata_and_trailers(self):
        result = protobuf_grpc.execute('grpc_invoke', {**self.cfg, 'grpcMethod': 'acme.orders.v1.Orders/GetOrder',
                                                       'grpcMetadata': {'x-tenant': 'abcd'}}, {'order_id': 'A-1'})
        self.assertEqual(result['response'], {'order_id': 'A-1', 'quantity': 4})
        self.assertEqual(result['trailers'], {'x-served-by': 'test'})

    def test_server_streaming_with_limit(self):
        result = protobuf_grpc.execute('grpc_invoke', {**self.cfg, 'grpcMethod': '/acme.orders.v1.Orders/ListOrders',
                                                       'grpcMaxMessages': 3}, {'order_id': 'S'})
        self.assertEqual([item['order_id'] for item in result['responses']], ['S-0', 'S-1', 'S-2'])
        self.assertTrue(result['truncated'])

    def test_status_errors_are_typed_faults(self):
        with self.assertRaises(protobuf_grpc.ProtobufFault) as caught:
            protobuf_grpc.execute('grpc_invoke', {**self.cfg, 'grpcMethod': 'acme.orders.v1.Orders/GetOrder'},
                                  {'order_id': 'missing'})
        self.assertEqual(caught.exception.fault_type, 'GRPC_STATUS')
        self.assertEqual(caught.exception.details['status'], 'NOT_FOUND')
        with self.assertRaises(protobuf_grpc.ProtobufFault) as caught:
            protobuf_grpc.execute('grpc_invoke', {**self.cfg, 'grpcMethod': 'acme.orders.v1.Orders/Nope'}, {})
        self.assertIn('has no method', str(caught.exception))
        with self.assertRaises(protobuf_grpc.ProtobufFault) as caught:
            protobuf_grpc.execute('grpc_invoke', {**self.cfg, 'grpcTarget': '127.0.0.1:1', 'timeoutSeconds': 1,
                                                  'grpcMethod': 'acme.orders.v1.Orders/GetOrder'}, {})
        self.assertIn(caught.exception.fault_type, ('GRPC_UNAVAILABLE', 'GRPC_TIMEOUT'))


class EngineLinks(unittest.TestCase):
    def test_exported_engine_links_new_modules(self):
        for operation in ('copybook_parse', 'copybook_render', 'copybook_layout',
                          'protobuf_parse', 'protobuf_render', 'grpc_invoke'):
            self.assertIn(('basic', operation), SUPPORTED)
            self.assertIn(operation, NEW_PROTOCOL_MODULES)


if __name__ == '__main__':
    unittest.main()
