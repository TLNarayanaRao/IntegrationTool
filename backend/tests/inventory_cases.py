"""One working flow or more for every activity in the Studio palette, with the answer it must give.

A flow is self-contained: every path (Studio Run, the Debug modes, the exported Python application and the
Control Plane worker) runs the same flows, in any order and side by side. The last step writes the values
listed in ``out`` to ``out/<flow>.json``; ``expect`` holds what that file must contain.

Add a flow here when an activity is added to the palette; test_inventory_core fails until there is one.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field

from app.models import EnvironmentProperty, Project, SharedResource, SharedVariable, TaskVariable, Transition
from tests.test_execution_parity_matrix import act, chain, edge, task


@dataclass
class Flow:
    name: str
    steps: list
    out: dict
    expect: dict
    links: list = field(default_factory=list)      # extra transitions
    variables: list = field(default_factory=list)
    extra: list = field(default_factory=list)      # activities beside the main chain (Catch flows)
    kind: str = 'starter'
    fails: bool = False                            # the job itself ends with a fault
    payload: dict = field(default_factory=dict)    # what the starter receives
    together: bool = False                         # needs parallel branches at the same time; Debug steps them in order

    def task(self):
        # A Sub Task writes the values, so that each of them is an ordinary mapped input.
        # HTTP Response ends a flow, so the values are written before it.
        body, last = (self.steps[:-1], self.steps[-1:]) if self.steps[-1].type == 'http_response' else (self.steps, [act('end', 'end')])
        main = [*body, act('save', 'call_task', operation='call', taskId='record', inputMappings={'flow': json.dumps(self.name), **{f'values.{name}': value for name, value in self.out.items()}}), *last]
        if self.steps[0].type == 'start' or self.steps[0].id == 'in':
            steps = main
        else:
            steps = [act('start', 'start'), *main]
        return task(self.name, [*steps, *self.extra], [*chain(*(step.id for step in steps)), *self.links], kind=self.kind,
                    task_variables=self.variables)


def step(identifier, kind, operation='', maps=None, **config):
    if operation:
        config['operation'] = operation
    if maps:
        config['inputMappings'] = maps
    return act(identifier, kind, **config)


def ref(identifier, path=''):
    return '${activities.' + identifier + '.output' + ('.' + path if path else '') + '}'


def b64(value):
    return base64.b64encode(value if isinstance(value, bytes) else value.encode()).decode()


def basic(identifier, operation, maps=None, **config):
    return step(identifier, 'basic', operation, maps, **config)


ROWS = [{'id': 1, 'name': 'Ann', 'amount': 120.5}, {'id': 2, 'name': 'Zoë', 'amount': 80}, {'id': 3, 'name': '東京', 'amount': 300}]
CSV = 'id,name,amount\n1,Ann,120.5\n2,Zoë,80\n3,東京,300\n'


# ------------------------------------------------------------------- files
def file_flows():
    write = lambda identifier, path, text, **config: step(identifier, 'file', 'write', {'textContent': json.dumps(text, ensure_ascii=False)},
                                                          path=path, createDirectories=True, overwrite=True, lineEndings='LF', **config)
    return [
        Flow('file_basics', [
            write('w', 'work/a/in.csv', CSV), step('mk', 'file', 'mkdir', path='work/a/new/deep', allowExisting=True, createDirectories=True),
            step('ex', 'file', 'exists', path='work/a/in.csv'), step('no', 'file', 'exists', path='work/a/none.csv'),
            step('rd', 'file', 'read', path='work/a/in.csv', readAs='Text'), step('sum', 'file', 'checksum', path='work/a/in.csv', checksumAlgorithm='SHA-256'),
            step('cp', 'file', 'copy', path='work/a/in.csv', destination='work/a/copy.csv', overwrite=True),
            step('eq', 'file', 'compare_content', path='work/a/in.csv', comparisonPath='work/a/copy.csv'),
            step('mv', 'file', 'rename', path='work/a/copy.csv', destination='work/a/old/moved.csv', createDirectories=True),
            step('ls', 'file', 'list', path='work/a', pattern='*.csv', listType='Only Files', recursive=True),
            step('parts', 'file', 'path_parts', path='work/a/in.csv'), step('wait', 'file', 'wait', path='work/a/in.csv', waitFor='Exists', timeoutSeconds=5),
            step('rm', 'file', 'delete', path='work/a/old/moved.csv'), step('gone', 'file', 'exists', path='work/a/old/moved.csv')],
            {'made': ref('mk', 'created'), 'there': ref('ex', 'exists'), 'missing': ref('no', 'exists'), 'text': ref('rd', 'textContent'),
             'same': ref('eq', 'identical'), 'count': ref('ls', 'count'), 'stem': ref('parts', 'stem'), 'extension': ref('parts', 'extension'),
             'waited': ref('wait', 'completed'), 'deleted': ref('rm', 'deleted'), 'gone': ref('gone', 'exists'), 'digest': ref('sum', 'checksum')},
            {'made': True, 'there': True, 'missing': False, 'text': CSV, 'same': True, 'count': 2, 'stem': 'in', 'extension': 'csv',
             'waited': True, 'deleted': True, 'gone': False, 'digest': __import__('hashlib').sha256(CSV.encode()).hexdigest()}),
        Flow('file_batches', [
            write('c', 'work/b/in.csv', CSV), write('x', 'work/b/in.xml', '<o><order><id>1</id></order><order><id>2</id></order></o>'),
            write('j', 'work/b/in.jsonl', '{"id":1}\n{"id":2}\n{"id":3}\n'), write('t', 'work/b/in.log', 'one\ntwo\n'),
            step('rc', 'file', 'read_batch_delimited', path='work/b/in.csv', hasHeader=True, delimiter=',', batchSize=2),
            step('rx', 'file', 'read_batch_xml', path='work/b/in.xml', recordElement='order', batchSize=10),
            step('rj', 'file', 'read_batch_json', path='work/b/in.jsonl', jsonLayout='JSON Lines', batchSize=10),
            step('rt', 'file', 'read_batch_text', path='work/b/in.log', batchSize=10)],
            {'csv': ref('rc', 'records'), 'csvEnd': ref('rc', 'endOfFile'), 'xml': ref('rx', 'count'), 'json': ref('rj', 'records'), 'text': ref('rt', 'records')},
            {'csv': [{'id': '1', 'name': 'Ann', 'amount': '120.5'}, {'id': '2', 'name': 'Zoë', 'amount': '80'}], 'csvEnd': False, 'xml': 2,
             'json': [{'id': 1}, {'id': 2}, {'id': 3}], 'text': ['one', 'two']}),
        Flow('file_poller', [step('in', 'file', 'poll', path='in', pattern='*.txt', eventType='Created', includeExisting=True, pollInterval=1)],
             {'name': ref('in', 'files.0.fileName')}, {'name': 'in.txt'}),
    ]


# ------------------------------------------------------------ data formats
COPYBOOK = '       01 ORDER-REC.\n          05 ORDER-ID PIC 9(5).\n          05 CUSTOMER PIC X(6).\n          05 AMOUNT PIC S9(5)V99 COMP-3.\n'
HL7 = 'MSH|^~\\&|LAB|HOSP|EHR|HOSP|20260301120000||ADT^A01|MSG1|P|2.5\rPID|1||4711||Müller^Jan\r'
EDI = ('ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *260301*1200*U*00401*000000101*0*P*>~GS*PO*SENDER*RECEIVER*20260301*1200*101*X*004010~'
       'ST*850*0001~BEG*00*SA*PO17**20260301~PO1*1*5*EA*9.95~CTT*1~SE*5*0001~GE*1*101~IEA*1*000000101~')
AVRO = {'type': 'record', 'name': 'Order', 'fields': [{'name': 'id', 'type': 'int'}, {'name': 'name', 'type': 'string'}]}


def data_flows(descriptor=''):
    return [
        Flow('json_xml', [
            step('jr', 'json', 'render', {'source': '{"id": 7, "name": "Zoë"}'}), step('jp', 'json', 'parse', {'jsonString': ref('jr', 'jsonString')}),
            step('xr', 'xml', 'render', {'source': '{"order": {"id": 7, "name": "A & B"}}'}), step('xp', 'xml', 'parse', {'xmlString': ref('xr', 'xmlString')})],
            {'id': ref('jp', 'id'), 'name': ref('jp', 'name'), 'xml': ref('xp', 'value.order.name')}, {'id': 7, 'name': 'Zoë', 'xml': 'A & B'}),
        Flow('flat_excel_avro', [
            step('p', 'flat', 'parse', {'text': json.dumps(CSV, ensure_ascii=False)}, inputSource='String', format='delimited', delimiter=',', header=True,
                 fields='id,name,amount', fieldTypes='integer,string,decimal'),
            step('r', 'flat', 'render', {'records': ref('p', 'records')}, format='delimited', delimiter=';', header=True, fields='id,name,amount'),
            step('xw', 'excel', 'write', {'records': ref('p', 'records')}, filePath='orders.xlsx', outputMode='file', sheetName='Orders', overwrite=True),
            step('xr', 'excel', 'read', filePath='orders.xlsx', sheetName='Orders', headerRow=1),
            step('ar', 'avro', 'render', {'value': '[{"id": 1, "name": "Zoë"}]'}, avroSchema=json.dumps(AVRO), avroMode='container'),
            step('ap', 'avro', 'parse', {'avroBytes': ref('ar', 'avroBytes')}, avroSchema=json.dumps(AVRO), avroMode='container')],
            {'count': ref('p', 'recordCount'), 'second': ref('p', 'records.1.name'), 'text': ref('r', 'text'), 'excel': ref('xr', 'workbook.sheets.0.rows.2.name'), 'avro': ref('ap', 'value')},
            {'count': 3, 'second': 'Zoë', 'excel': '東京', 'avro': [{'id': 1, 'name': 'Zoë'}]}),
        Flow('yaml_template_patch', [
            basic('yr', 'yaml_render', {'yamlData': '{"server": {"port": 8080, "name": "Zoë"}}'}), basic('yp', 'yaml_parse', {'yamlText': ref('yr', 'text')}),
            basic('t', 'render_template', {'data': '{"name": "A <b>"}'}, template='Dear {{name}}', escapeMode='html'),
            basic('pa', 'json_patch', {'document': '{"status": "OPEN", "id": 1}', 'patch': '[{"op": "replace", "path": "/status", "value": "SHIPPED"}]'}, patchMode='apply'),
            basic('q', 'query_records', {'records': json.dumps(ROWS)}, filter='amount > 100', sortBy='amount desc', limit=10),
            basic('v', 'validate_document', {'document': '{"id": "x"}'}, validationMode='report', documentType='json', schemaText=json.dumps({'type': 'object', 'properties': {'id': {'type': 'integer'}}}))],
            {'port': ref('yp', 'data.server.port'), 'name': ref('yp', 'data.server.name'), 'text': ref('t', 'text'), 'status': ref('pa', 'document.status'),
             'ids': ref('q', 'records'), 'valid': ref('v', 'valid')},
            {'port': 8080, 'name': 'Zoë', 'text': 'Dear A &lt;b&gt;', 'status': 'SHIPPED', 'ids': [ROWS[2], ROWS[0]], 'valid': False}),
        Flow('codecs', [
            basic('c', 'compress_payload', {'payload': '"Zoë 東京"'}, payloadCompression='GZIP', payloadSourceFormat='Text'),
            basic('d', 'decompress_payload', {'payload': ref('c', 'binaryContent')}, payloadCompression='GZIP', payloadResultFormat='Text'),
            basic('z', 'pack_zip_payload', {'entries': '[{"entryPath": "a/b.txt", "textContent": "hello"}]'}),
            basic('u', 'unpack_zip_payload', {'payload': ref('z', 'binaryContent')}),
            basic('t', 'transcode_payload_text', {'payload': json.dumps(b64('HELLO 12'.encode('cp037')))}, sourceEncoding='EBCDIC-CP037', targetEncoding='UTF-8')],
            {'text': ref('d', 'text'), 'entry': ref('u', 'entries.0.entryPath'), 'content': ref('u', 'entries.0.binaryContent'), 'ebcdic': ref('t', 'text')},
            {'text': 'Zoë 東京', 'entry': 'a/b.txt', 'content': b64('hello'), 'ebcdic': 'HELLO 12'}),
        Flow('copybook', [
            basic('l', 'copybook_layout', copybook=COPYBOOK), basic('r', 'copybook_render', {'copybookRecords': '[{"ORDER-ID": 17, "CUSTOMER": "ANN", "AMOUNT": "-12.50"}]'}, copybook=COPYBOOK, copybookEncoding='cp037', copybookRecordFormat='fixed'),
            basic('p', 'copybook_parse', {'copybookData': ref('r', 'payload')}, copybook=COPYBOOK, copybookEncoding='cp037', copybookRecordFormat='fixed')],
            {'length': ref('l', 'recordLength'), 'id': ref('p', 'records.0.ORDER-ID'), 'customer': ref('p', 'records.0.CUSTOMER'), 'amount': 'string(' + ref('p', 'records.0.AMOUNT') + ')'},
            {'length': 15, 'id': 17, 'customer': 'ANN'}),
        Flow('protobuf', [
            basic('r', 'protobuf_render', {'protobufMessage': '{"name": "Zoë", "number": 7}'}, descriptorSet=descriptor, messageType='demo.Order'),
            basic('p', 'protobuf_parse', {'protobufData': ref('r', 'payload')}, descriptorSet=descriptor, messageType='demo.Order')],
            {'name': ref('p', 'message.name'), 'number': ref('p', 'message.number')}, {'name': 'Zoë', 'number': 7}),
        Flow('hl7', [
            basic('p', 'hl7_parse', {'hl7Message': json.dumps(HL7)}), basic('r', 'hl7_render', {'hl7Segments': ref('p', 'segments')}),
            basic('a', 'hl7_ack', {'hl7Message': json.dumps(HL7)}, ackCode='AA')],
            {'trigger': ref('p', 'triggerEvent'), 'text': ref('r', 'message'), 'ack': 'contains(' + ref('a', 'message') + ', "MSA|AA|MSG1")'}, {'trigger': 'A01', 'ack': True}),
        Flow('edi', [
            basic('s', 'edi_split', {'payload': json.dumps(EDI)}), basic('p', 'edi_parse', {'payload': json.dumps(EDI)}),
            basic('r', 'edi_render', {'payload': ref('p')}, ediRecalculateEnvelopes=True),
            basic('a', 'edi_ack_create', {'payload': ref('p'), 'ackInterchangeControl': '"000000201"', 'ackGroupControl': '"201"'}, ackType='997'),
            basic('k', 'edi_ack_read', {'payload': ref('a', 'text')})],
            {'count': 'count(' + ref('s', 'interchanges') + ')', 'control': ref('p', 'controlNumber'), 'text': ref('r', 'text'), 'acks': 'count(' + ref('k', 'transactions') + ')'},
            {'count': 1, 'control': '000000101', 'text': EDI, 'acks': 1}),
        Flow('events_contracts', [
            basic('e', 'cloudevent_encode', {'eventAttributes': '{"source": "/shop", "type": "order.created", "id": "1", "time": "2026-03-01T12:00:00Z"}', 'payload': '{"orderId": 17}'}),
            basic('d', 'cloudevent_decode', {'payload': ref('e')})],
            {'type': ref('d', 'type'), 'orderId': ref('d', 'data.orderId')}, {'type': 'order.created', 'orderId': 17}),
        Flow('asyncapi', [basic('v', 'asyncapi_validate', {'payload': '{"orderId": 17}'}, operationId='receiveOrder', asyncApiDocument=ASYNCAPI)],
             {'same': ref('v', 'orderId')}, {'same': 17}),
        Flow('email_parse', [basic('p', 'email_parse', {'payload': json.dumps('From: a@example.org\r\nTo: b@example.org\r\nSubject: Hello\r\nContent-Type: text/plain\r\n\r\nBody\r\n')})],
             {'subject': ref('p', 'subject')}, {'subject': 'Hello'}),
    ]


ASYNCAPI = json.dumps({'asyncapi': '3.0.0', 'info': {'title': 'Orders', 'version': '1'}, 'channels': {'orders': {'address': 'orders', 'messages': {'Order': {'payload': {
    'type': 'object', 'required': ['orderId'], 'properties': {'orderId': {'type': 'integer'}}}}}}},
    'operations': {'receiveOrder': {'action': 'receive', 'channel': {'$ref': '#/channels/orders'}}}})


# -------------------------------------------------------- logic and state
def logic_flows(echo):
    return [
        Flow('records', [
            basic('j', 'join_records', {'records': '[{"cid": 1}, {"cid": 9}]', 'referenceRows': '[{"id": 1, "n": "Ann"}]'}, recordKey='cid', referenceKey='id', joinMode='Left'),
            basic('c', 'compare_records', {'previousRows': '[{"id": 1, "v": 1}, {"id": 2, "v": 1}]', 'currentRows': '[{"id": 1, "v": 2}, {"id": 3, "v": 1}]'}, recordKey='id'),
            basic('s', 'split_records', {'payload': json.dumps(ROWS)}, batchSize=2),
            basic('t', 'control_totals', {'records': json.dumps(ROWS), 'expectedCount': '3', 'expectedTotal': '500.5'}, amountPath='amount', onMismatch='Report')],
            {'match': ref('j', 'joined.0.match.n'), 'before': ref('c', 'updated.0.before.v'), 'after': ref('c', 'updated.0.after.v'),
             'batches': 'count(' + ref('s', 'batches') + ')', 'valid': ref('t', 'valid')},
            {'match': 'Ann', 'before': 1, 'after': 2, 'batches': 2, 'valid': True}),
        Flow('variables', [
            basic('a', 'assign', {'value': 'add(${vars.n}, 1)'}, variable='n'), basic('g', 'get_process_variable', variable='n'),
            basic('ss', 'set_shared_variable', {'value': '"v1"'}, variableId='sv', sharedVariableId='sv', variable='sv'),
            basic('sg', 'get_shared_variable', variableId='sv', sharedVariableId='sv', variable='sv'),
            basic('cp', 'checkpoint', checkpointName='after'), basic('sl', 'sleep', duration=1, unit='milliseconds'),
            basic('w', 'schedule_window', timezone='UTC', windows='Mon-Sun 00:00-24:00'),
            basic('x', 'external_command', command=echo, timeoutSeconds=30, provideCommandOutput=True)],
            {'n': ref('g', 'value'), 'shared': ref('sg', 'value'), 'slept': ref('sl', 'sleptMilliseconds'), 'open': ref('w', 'open'), 'code': ref('x', 'returnCode')},
            {'n': 2, 'shared': 'v1', 'slept': 1, 'open': True, 'code': 0}, variables=[TaskVariable(name='n', data_type='integer', value=1)]),
        Flow('message_state', [
            basic('d', 'deduplicate', {'messageKey': '"k1"', 'payload': '{"a": 1}'}, namespace='ns'), basic('d2', 'deduplicate', {'messageKey': '"k1"', 'payload': '{"a": 1}'}, namespace='ns'),
            basic('r', 'message_receipt', {'messageKey': ref('d', 'messageKey'), 'claimToken': ref('d', 'claimToken')}, namespace='ns', action='complete'),
            basic('p', 'replay_messages', namespace='ns', action='list', limit=10),
            basic('a1', 'aggregate_messages', {'correlationKey': '"c"', 'messageId': '"1"', 'payload': '{"p": 1}'}, namespace='ag', expectedCount=2),
            basic('a2', 'aggregate_messages', {'correlationKey': '"c"', 'messageId': '"2"', 'payload': '{"p": 2}'}, namespace='ag', expectedCount=2),
            basic('wr', 'watermark_read', {'watermarkKey': '"m"'}, watermarkNamespace='w'), basic('ws', 'watermark_save', {'watermarkKey': '"m"', 'watermark': '"2026-03-01"', 'expectedVersion': ref('wr', 'version')}, watermarkNamespace='w'),
            basic('w2', 'watermark_read', {'watermarkKey': '"m"'}, watermarkNamespace='w')],
            {'first': ref('d', 'accepted'), 'again': ref('d2', 'accepted'), 'status': ref('r', 'status'), 'replay': ref('p', 'count'), 'one': ref('a1', 'ready'), 'two': ref('a2', 'ready'),
             'records': ref('a2', 'records'), 'before': ref('wr', 'watermark'), 'saved': ref('ws', 'saved'), 'mark': ref('w2', 'watermark')},
            {'first': True, 'again': False, 'status': 'completed', 'one': False, 'two': True, 'before': None, 'saved': True, 'mark': '2026-03-01'}),
        Flow('stores', [
            basic('s', 'store_message', {'payload': '{"id": 1}', 'messageKey': '"1"'}, storeName='st'), basic('t', 'take_message', storeName='st', maxAttempts=4),
            basic('e', 'settle_message', {'messageId': ref('t', 'messageId'), 'claimToken': ref('t', 'claimToken')}, storeName='st', outcome='delivered'), basic('t2', 'take_message', storeName='st', maxAttempts=4),
            basic('f', 'find_changes', {'records': json.dumps(ROWS)}, changeProfile='cp', recordKey='id'), basic('fc', 'confirm_changes', {'changeToken': ref('f', 'changeToken')}, changeProfile='cp'),
            basic('f2', 'find_changes', {'records': json.dumps(ROWS[:2])}, changeProfile='cp', recordKey='id'),
            basic('g', 'golden_match', {'source': '"CRM"', 'sourceId': '"4711"', 'record': '{"email": "a@example.org", "name": "Ann"}'}, goldenDomain='customer', matchRules='email', matchFields='email'),
            basic('gg', 'golden_get', {'source': '"CRM"', 'sourceId': '"4711"'}, goldenDomain='customer')],
            {'payload': ref('t', 'payload'), 'empty': ref('t2', 'found'), 'added': 'count(' + ref('f', 'added') + ')', 'confirmed': ref('fc', 'confirmed'), 'addedAgain': 'count(' + ref('f2', 'added') + ')',
             'golden': ref('gg', 'record.name')},
            {'payload': {'id': 1}, 'empty': False, 'added': 3, 'confirmed': True, 'addedAgain': 0, 'golden': 'Ann'}),
        Flow('signals', [basic('n', 'signal_notify', {'signalKey': '"early"', 'message': '{"a": 1}'}, keepSeconds=30, retainSeconds=30), basic('w', 'signal_wait', {'signalKey': '"early"'}, timeoutSeconds=5)],
             {'message': ref('w', 'message')}, {'message': {'a': 1}}),
        Flow('patterns', [
            basic('cp', 'cache_put', {'cacheKey': '"k"', 'value': '{"v": 1}'}, cacheNamespace='cn', ttlSeconds=60), basic('cg', 'cache_get', {'cacheKey': '"k"'}, cacheNamespace='cn'),
            basic('cd', 'cache_delete', {'cacheKey': '"k"'}, cacheNamespace='cn'), basic('c2', 'cache_get', {'cacheKey': '"k"'}, cacheNamespace='cn'),
            basic('rl', 'rate_limit', rateLimitKey='r', ratePerSecond=100, burst=100, rateLimitMode='wait'),
            basic('st', 'claim_check_store', {'payload': '"big text"'}, claimStore='directory', claimDirectory='work/claims', ttlSeconds=600),
            basic('rt', 'claim_check_retrieve', {'ticket': ref('st', 'ticket')}, claimDirectory='work/claims'), basic('dl', 'claim_check_delete', {'ticket': ref('st', 'ticket')}, claimDirectory='work/claims'),
            basic('r2', 'resequence', {'correlationKey': '"c"', 'sequenceNumber': '2', 'payload': '"b"'}, namespace='rs', action='submit'),
            basic('r1', 'resequence', {'correlationKey': '"c"', 'sequenceNumber': '1', 'payload': '"a"'}, namespace='rs', action='submit')],
            {'hit': ref('cg', 'value.v'), 'miss': ref('c2', 'hit'), 'claim': ref('rt', 'payload'), 'removed': ref('dl', 'deleted'), 'held': 'count(' + ref('r2', 'records') + ')', 'order': 'count(' + ref('r1', 'records') + ')'},
            {'hit': 1, 'miss': False, 'claim': 'big text', 'removed': True, 'held': 0, 'order': 2}),
        Flow('faults', [step('log', 'log', 'write', {'message': '"before"', 'fields': '{"id": 1}'}, level='INFO'), step('boom', 'throw', 'throw', {'type': '"INVALID"', 'code': '"E1"', 'message': '"no lines"'})],
             {'never': '1'}, {'caught': 'no lines', 'type': 'INVALID'}, fails=True,
             extra=[act('c', 'catch', operation='catch', catchAll=True), act('cs', 'call_task', operation='call', taskId='record', inputMappings={
                 'flow': '"faults"', 'values.caught': '${context.error.message}', 'values.type': '${context.error.type}'}), act('re', 'rethrow', operation='rethrow')],
             links=chain('c', 'cs', 're')),
        Flow('code', [
            step('m', 'mapper', 'map', mappings=[{'target': 'name', 'constant': 'zoë', 'targetType': 'string', 'functions': ['upperCase']}]),
            step('st', 'script_transform', 'transform', {'payload': '{"net": 2, "tax": 1}'}, script='%mina 2.0\noutput application/json\n---\n{total: payload.net + payload.tax}'),
            step('py', 'python', 'invoke', {'parameters': '{"gross": 119, "rate": 19}'}, mode='Inline source', function='net', sourceCode='def net(gross, rate):\n    return round(gross / (1 + rate / 100), 2)\n'),
            step('sub', 'call_task', 'call', {'n': '5'}, taskId='helper')],
            {'name': ref('m', 'name'), 'total': ref('st', 'total'), 'net': ref('py', 'result'), 'sub': ref('sub', 'twice')}, {'name': 'ZOË', 'total': 3, 'net': 100.0, 'sub': 10}),
        Flow('timer', [step('in', 'timer', 'schedule', scheduleMode='cron', cronExpression='0 0 * * *')],
             {'ran': '"yes"'}, {'ran': 'yes'}),
    ]


def recorder():
    return task('record', [act('start', 'start'), act('write', 'file', operation='write', createDirectories=True, overwrite=True,
                                                      inputMappings={'path': 'concat("out/", ${input.flow}, ".json")', 'textContent': '${input.values}'}), act('end', 'end')],
                chain('start', 'write', 'end'), kind='subtask')


def helper():
    return task('helper', [act('start', 'start'), act('end', 'end', inputMappings={'twice': 'multiply(${input.n}, 2)'})], [Transition(id='x', source='start', target='end')], kind='subtask')


# ---------------------------------------------------------------- security
def security_flows():
    key, secret, hook = ('${properties.inventory.%s}' % name for name in ('key', 'secret', 'hook'))
    return [
        Flow('crypto', [
            basic('js', 'jwt_sign', {'claims': '{"orderId": 17}'}, jwtAlgorithm='HS256', jwtSecret=secret, expiresInSeconds=300),
            basic('jv', 'jwt_verify', {'token': ref('js', 'token')}, allowedAlgorithms='HS256', keySource='static', jwtSecret=secret),
            basic('e', 'encrypt_payload', {'payload': '{"card": "x"}'}, encryptionMode='AES-256-GCM', encryptionSecret=key), basic('d', 'decrypt_payload', {'envelope': ref('e', 'envelope')}, encryptionSecret=key),
            basic('s', 'sign_payload', {'payload': '"text"'}, signatureAlgorithm='HMAC-SHA256', signingSecret=secret),
            basic('v', 'verify_signature', {'payload': '"text"', 'signature': ref('s', 'signature')}, signatureAlgorithm='HMAC-SHA256', signingSecret=secret),
            basic('m', 'data_mask', {'payload': '{"mail": "ann@example.org"}'}, maskMode='mask', detectors='email'), basic('h', 'hash_payload', {'payload': '{"b": 1, "a": 2}'}, hashAlgorithm='SHA-256', keyFields='a, b'),
            basic('h2', 'hash_payload', {'payload': '{"a": 2, "b": 1, "c": 3}'}, hashAlgorithm='SHA-256', keyFields='a, b'),
            basic('ws', 'webhook_sign', {'body': '"{}"'}, webhookProfile='standard', signingSecret=hook),
            basic('wv', 'webhook_verify', {'headers': ref('ws', 'headers'), 'body': ref('ws', 'body')}, webhookProfile='standard', signingSecret=hook)],
            {'claim': ref('jv', 'claims.orderId'), 'card': ref('d', 'payload.card'), 'valid': ref('v', 'valid'), 'leak': 'contains(string(' + ref('m', 'payload') + '), "ann@example.org")',
             'same': 'compare(' + ref('h', 'digest') + ', ' + ref('h2', 'digest') + ')', 'hook': ref('wv', 'valid')},
            {'claim': 17, 'card': 'x', 'valid': True, 'leak': False, 'same': 0, 'hook': True})]


# --------------------------------------------------------------- databases
def database_flows():
    db = lambda identifier, operation, sql='', maps=None, **config: step(identifier, 'jdbc', operation, maps, resourceId='db', **({'sql': sql} if sql else {}), **config)
    row = lambda *names: [{'name': name, 'type': kind, 'direction': 'IN'} for name, kind in names]
    return [
        Flow('jdbc', [
            db('c', 'dynamic', 'create table if not exists orders (id integer primary key, name text)'), db('h', 'health_check'),
            db('i', 'insert', 'insert into orders(id, name) values (:id, :name)', {'parameters.id': '7', 'parameters.name': '"Zoë"'}, preparedParameters=row(('id', 'integer'), ('name', 'string'))),
            db('u', 'update', 'update orders set name = :name where id = :id', {'parameters.id': '7', 'parameters.name': '"東京"'}, preparedParameters=row(('name', 'string'), ('id', 'integer'))),
            db('q', 'query', 'select id, name from orders where id = :id', {'parameters.id': '7'}, preparedParameters=row(('id', 'integer'))), db('m', 'metadata', tablePattern='orders', table='orders'),
            db('d', 'delete', 'delete from orders where id = :id', {'parameters.id': '7'}, preparedParameters=row(('id', 'integer'))),
            db('t', 'truncate', 'delete from orders'), db('q2', 'query', 'select count(*) as n from orders')],
            {'ok': ref('h', 'ok'), 'inserted': ref('i', 'noOfUpdates'), 'updated': ref('u', 'noOfUpdates'), 'rows': ref('q', 'rows'), 'deleted': ref('d', 'noOfUpdates'), 'left': ref('q2', 'rows.0.n')},
            {'ok': True, 'inserted': 1, 'updated': 1, 'rows': [{'id': 7, 'name': '東京'}], 'deleted': 1, 'left': 0}),
        Flow('snowflake', [
            step('i', 'snowflake', 'insert', {'records': '[{"ID": 1}, {"ID": 2}]'}, resourceId='sf', tableName='T'), step('q', 'snowflake', 'query', resourceId='sf', statement='select 1', mockRows=[{'TOTAL': 5}]),
            step('u', 'snowflake', 'update', {'records': '[{"ID": 1, "S": "x"}]'}, resourceId='sf', tableName='T', valueColumns='S', parameterColumns='ID'),
            step('d', 'snowflake', 'delete', {'records': '[{"ID": 1}]'}, resourceId='sf', tableName='T', parameterColumns='ID'), step('b', 'snowflake', 'bulk_load', {'records': '[{"ID": 1}]'}, resourceId='sf', tableName='T')],
            {'inserted': ref('i', 'rowsAffected'), 'updated': ref('u', 'rowsAffected'), 'deleted': ref('d', 'rowsAffected'), 'loaded': ref('b', 'loadResults.0.ROWS_LOADED')},
            {'inserted': 2, 'updated': 1, 'deleted': 1, 'loaded': 1}),
    ]


# --------------------------------------------------------------- messaging
def messaging_flows():
    """Memory brokers: the same semantics as a real one inside one application."""
    return [
        Flow('kafka', [step('s', 'kafka', 'send', {'message': '{"id": 1, "n": "Zoë"}', 'key': '"k"'}, resourceId='kafka', topic='t1'), step('g', 'kafka', 'get', resourceId='kafka', topic='t1', groupId='g1', timeout=1, maxMessages=5, valueDeserializer='JSON')],
             {'count': ref('g', 'count'), 'name': ref('g', 'messages.0.data.n')}, {'count': 1, 'name': 'Zoë'}),
        Flow('amqp', [step('s', 'amqp', 'send', {'body': '"order-1"'}, resourceId='amqp', queueName='q1'), step('s2', 'amqp', 'send', {'body': '"order-2"'}, resourceId='amqp', queueName='q1'),
                      step('g', 'amqp', 'get', resourceId='amqp', queueName='q1', acknowledgeMode='Client'), step('c', 'confirm', 'acknowledge', {'ackId': ref('g', 'ackId')}),
                      step('g2', 'amqp', 'get', resourceId='amqp', queueName='q1', acknowledgeMode='Client or Dead Letter Queue'), step('dl', 'amqp', 'dead_letter', {'settlementToken': ref('g2', 'settlementToken'), 'deadLetterReason': '"BAD"'}, resourceId='amqp'),
                      step('g3', 'amqp', 'get', resourceId='amqp', queueName='q1', receiveTimeoutSeconds=1)],
             {'first': ref('g', 'body'), 'confirmed': ref('c', 'confirmed'), 'second': ref('g2', 'body'), 'empty': ref('g3', 'received')}, {'first': 'order-1', 'confirmed': True, 'second': 'order-2', 'empty': False}),
        *[Flow(f'{kind}_send_receive', [step('s', kind, send, {'message': '{"id": 1, "n": "Zoë"}', 'dynamicProperties': '{"region": "EU"}'}, resourceId=kind, destination=f'{kind}.q1'),
                                        step('g', kind, get, resourceId=kind, destination=f'{kind}.q1', queue=f'{kind}.q1', receiveTimeout=2000, timeout=2)],
               {'received': ref('g', 'received'), 'name': ref('g', 'body.n'), 'region': ref('g', 'properties.region')}, {'received': True, 'name': 'Zoë', 'region': 'EU'})
          for kind, send, get in (('jms', 'send_message', 'get_queue_message'),)],
    ]


def request_flows():
    """One branch asks and waits; the other one takes the request and answers it."""
    return [Flow(f'{kind}_request_reply', [
            step('ask', kind, 'request_reply', {'message': '{"sku": "A"}'}, resourceId=kind, destination=f'{kind}.ask', requestTimeout=10000)],
            {'received': ref('ask', 'received'), 'price': ref('ask', 'body.price')}, {'received': True, 'price': 5},
            extra=[step('take', kind, wait, resourceId=kind, destination=f'{kind}.ask', receiveTimeout=10000),
                   step('answer', kind, reply, {'message': '{"price": 5}'}, resourceId=kind)],
            links=chain('start', 'take', 'answer', 'end'), together=True)
        for kind, wait, reply in (('jms', 'wait_request', 'reply_message'), ('ems', 'queue_receiver', 'reply'))]


def sap_flows():
    """The mock connection of Studio answers without a SAP system; the parser and the converter do their real work."""
    sap = lambda identifier, operation, maps=None, **config: step(identifier, 'sap', operation, maps, resourceId='sap', **config)
    return [
        Flow('sap_idoc', [sap('p', 'idoc_parser', {'SAPIDoc': json.dumps(IDOC)}), sap('r', 'idoc_renderer', {'payload': ref('p', 'SAPIDoc')}, idocType='ORDERS05'),
                          sap('v', 'idoc_converter', {'SAPIDoc': json.dumps(IDOC)}, idocType='ORDERS05'), sap('d', 'idoc_reader', {'payload': json.dumps(IDOC)}, idocType='ORDERS05'),
                          sap('o', 'post_idoc', {'payload': json.dumps(IDOC)}, idocType='ORDERS05', idocInputMode='tRFC'), sap('a', 'idoc_acknowledgment', {'payload': '{"idocNumber": "17"}'}, status='53'),
                          sap('c', 'idoc_confirmation', {'payload': '{"idocNumber": "17"}'}, status='53')],
             {'number': ref('p', 'SAPIDoc.ORDERS05.IDOC.EDI_DC40.DOCNUM'), 'acknowledged': ref('a', 'acknowledged'), 'confirmed': ref('c', 'acknowledged'), 'idoc': ref('a', 'idocNumber')},
             {'number': '17', 'acknowledged': True, 'confirmed': True, 'idoc': '17'}),
        Flow('sap_rfc', [sap('s', 'dynamic_connection'), sap('i', 'invoke_rfc_bapi', {'importParameters': '{"REQUTEXT": "Zoë"}'}, functionName='STFC_CONNECTION'),
                         sap('t', 'read_table', tableName='T000', rowCount=5), sap('y', 'reply_rfc_bapi', {'payload': '{"ECHO": "Zoë"}'}, functionName='Z_ASK')],
             {'function': ref('i', 'function'), 'table': ref('t', 'table'), 'replied': ref('y', 'replied'), 'echo': ref('y', 'response.ECHO')},
             {'function': 'STFC_CONNECTION', 'table': 'T000', 'replied': True, 'echo': 'Zoë'}),
        Flow('sap_to_brokers', [sap('p', 'idoc_parser', {'IDoc': json.dumps(IDOC)}), sap('x', 'idoc_parser', {'IDoc': json.dumps(IDOC)}, idocOutputMode='XML'),
                                step('k', 'kafka', 'send', {'message': ref('p', 'SAPIDoc')}, resourceId='kafka', topic='idocs'), step('q', 'jms', 'send_message', {'message': ref('x', 'IDocXML')}, resourceId='jms', destination='idocs'),
                                step('kg', 'kafka', 'get', resourceId='kafka', topic='idocs', groupId='idocs', timeout=2, valueDeserializer='JSON'), step('qg', 'jms', 'get_queue_message', resourceId='jms', queue='idocs', receiveTimeout=2000)],
             {'order': ref('kg', 'messages.0.data.ORDERS05.IDOC.E1EDK01.BELNR'), 'xml': 'contains(' + ref('qg', 'body') + ', "<BELNR>PO17</BELNR>")'}, {'order': 'PO17', 'xml': True}),
        Flow('on_idoc', [sap('in', 'idoc_listener', idocType='ORDERS05')], {'received': ref('in', 'received')}, {'received': True}),
        Flow('on_rfc', [sap('in', 'rfc_bapi_listener', functionName='Z_ASK')], {'received': ref('in', 'received')}, {'received': True}),
    ]


IDOC = ('<ORDERS05><IDOC BEGIN="1"><EDI_DC40 SEGMENT="1"><TABNAM>EDI_DC40</TABNAM><DOCNUM>17</DOCNUM><IDOCTYP>ORDERS05</IDOCTYP><MESTYP>ORDERS</MESTYP></EDI_DC40>'
        '<E1EDK01 SEGMENT="1"><CURCY>EUR</CURCY><BELNR>PO17</BELNR></E1EDK01></IDOC></ORDERS05>')


def inbound_flows():
    """Web starters with the request that a caller sends; over a real socket they run in test_inventory_worker."""
    soap = '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><Ask>Zoë</Ask></soap:Body></soap:Envelope>'
    request = lambda body, path='/x', **more: {'method': 'POST', 'path': path, 'headers': {'content-type': 'application/json'}, 'query': {}, 'pathParameters': {'id': '17'}, 'body': body, **more}
    return [
        Flow('on_http', [step('in', 'http_listener', 'listen', path='/inventory/http/{id}', methods='POST'),
                         step('r', 'http_response', 'response', {'body': '{"id": ' + ref('in', 'pathParameters.id') + '}'}, statusCode=201, contentType='application/json')],
             {'name': ref('in', 'body.name'), 'id': ref('in', 'pathParameters.id')}, {'name': 'Zoë', 'id': '17'}, payload=request({'name': 'Zoë'})),
        Flow('on_rest', [step('in', 'rest', 'receiver', path='/inventory/rest/{id}', methods='POST')], {'name': ref('in', 'body.name')}, {'name': 'Zoë'}, payload=request({'name': 'Zoë'})),
        Flow('on_soap', [step('in', 'soap', 'service', path='/inventory/soap', operationName='Ask')], {'ok': 'contains(string(' + ref('in', 'envelope') + '), "Zoë")'}, {'ok': True}, payload=request(soap, envelope=soap, operation='Ask')),
        Flow('on_mcp', [step('in', 'http_listener', 'listen', path='/inventory/mcp', methods='POST'), basic('m', 'mcp_server', {'request': ref('in')}, serverName='inventory', mcpTools='helper | double | Doubles a number')],
             {'status': ref('m', 'statusCode'), 'server': 'contains(string(' + ref('m', 'body') + '), "inventory")'}, {'status': 200, 'server': True},
             payload=request({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}})),
    ]


def java_flow():
    return Flow('java', [step('j', 'java', 'invoke', {'parameters': '[4, 5]'}, mode='Inline source', className='Price', method='net', timeout=60,
                              sourceCode='public class Price { public static int net(int a, int b) { return a * b; } }')], {'net': ref('j', 'methodReturnValue')}, {'net': 20})


def event_flows():
    """Starters. Each job starts with one message that a flow before it published; see ``publish``."""
    save = {'data': ref('in', 'messages.0.data')}
    one = {'data': {'id': 1, 'n': 'Zoë'}}
    return [
        Flow('on_kafka', [step('in', 'kafka', 'receive', resourceId='kafka', topic='in.kafka', groupId='g', timeout=5, valueDeserializer='JSON')], save, one),
        Flow('on_pubsub', [step('in', 'pubsub', 'subscribe', resourceId='pubsub', subscription='in.pubsub', topic='in.pubsub', destination='in.pubsub', receiveTimeout=5, timeout=5, valueDeserializer='JSON')], save, one),
        Flow('on_amqp', [step('in', 'amqp', 'receive', resourceId='amqp', queueName='in.amqp', acknowledgeMode='After job succeeds')], {'data': ref('in', 'body')}, one),
        Flow('on_ems_queue', [step('in', 'ems', 'queue_receiver', resourceId='ems', destination='in.ems', receiveTimeout=5000, timeout=5, acknowledgeMode='After job succeeds')], {'data': ref('in', 'body')}, one),
        Flow('on_ems_topic', [step('in', 'ems', 'topic_subscriber', resourceId='ems', destination='in.ems.topic', receiveTimeout=5000, timeout=5)], {'data': ref('in', 'body')}, one),
        Flow('on_jms', [step('in', 'jms', 'receive_message', resourceId='jms', destination='in.jms', receiveTimeout=5000, timeout=5)], {'data': ref('in', 'body')}, one),
    ]


PUBLISH = [step('p1', 'kafka', 'send', {'message': '{"id": 1, "n": "Zoë"}'}, resourceId='kafka', topic='in.kafka'),
           step('p2', 'pubsub', 'publish', {'data': '{"id": 1, "n": "Zoë"}'}, resourceId='pubsub', topic='in.pubsub'),
           step('p3', 'amqp', 'send', {'body': '{"id": 1, "n": "Zoë"}'}, resourceId='amqp', queueName='in.amqp'),
           step('p4', 'ems', 'send', {'message': '{"id": 1, "n": "Zoë"}'}, resourceId='ems', destination='in.ems'),
           step('p5', 'ems', 'publish', {'message': '{"id": 1, "n": "Zoë"}'}, resourceId='ems', destination='in.ems.topic'),
           step('p6', 'jms', 'send_message', {'message': '{"id": 1, "n": "Zoë"}'}, resourceId='jms', destination='in.jms')]


def publisher():
    return Flow('publish', PUBLISH, {'sent': '6'}, {'sent': 6})


RESOURCES = [*(SharedResource(id=kind, name=kind.upper(), type=kind, config={'mode': 'memory'}) for kind in ('kafka', 'pubsub', 'amqp', 'ems', 'jms')),
             SharedResource(id='db', name='DB', type='jdbc', config={'driver': 'sqlite', 'url': 'inventory.sqlite'}),
             SharedResource(id='sf', name='SF', type='snowflake', config={'mode': 'mock'}), SharedResource(id='sap', name='SAP', type='sap', config={'mode': 'mock'})]


# Made up for these flows; they protect nothing.
PROPERTIES = {'app.region': 'emea', 'inventory.key': b64(b'0123456789abcdef0123456789abcdef'),
              'inventory.secret': 'only-for-the-inventory-tests-32-bytes', 'inventory.hook': 'whsec_' + b64(b'0123456789abcdef0123456789abcdef')}


def project(flows, *tasks, resources=()):
    return Project(id='inventory', name='Inventory', active_environment='local', resources=[*RESOURCES, *resources], tasks=[*(flow.task() for flow in flows), helper(), recorder(), *tasks],
                   shared_variables=[SharedVariable(id='sv', name='sv', data_type='string', value='v0')], properties={'local': [EnvironmentProperty(key=key, value=value) for key, value in PROPERTIES.items()]})
