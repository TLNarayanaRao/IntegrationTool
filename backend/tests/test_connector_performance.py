"""Connector behaviour that keeps message flows fast: each test guards one measured bottleneck."""
import asyncio
import copy
import sys
import threading
import time
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.flow_graph import snapshot_value
from app.kafka_client import DeliveryPoller
from app.models import SharedResource
from app.runtime import WorkflowRuntime
from app.sap import SapAdapter


def kafka_module(producer):
    module = types.ModuleType('confluent_kafka')
    module.Producer, module.Consumer, module.TopicPartition = producer, object, object
    return module


def context():
    resource = SharedResource(id='k', type='kafka', name='Kafka', config={'bootstrapServers': 'localhost:9092'})
    return {'resources': {'k': resource}, 'input': {}, 'last': {}, 'properties': {}, 'vars': {}, 'context': {}}


class KafkaSendTests(unittest.TestCase):
    def test_a_transactional_id_selects_the_settings_kafka_requires(self):
        configs = []
        class Producer:
            def __init__(self, config): configs.append(config); self.callback = None
            def init_transactions(self, _timeout=None): pass
            begin_transaction = commit_transaction = abort_transaction = init_transactions
            def produce(self, *_args, callback, **_kwargs): self.callback = callback
            def poll(self, _timeout):
                if self.callback: self.callback(None, SimpleNamespace(partition=lambda: 0, offset=lambda: 1, timestamp=lambda: (1, 1)))
            def flush(self, _timeout): return 0
        runtime = WorkflowRuntime()
        with patch.dict(sys.modules, {'confluent_kafka': kafka_module(Producer)}):
            asyncio.run(runtime.messaging('kafka', {'resourceId': 'k', 'topic': 't', 'data': 'x', 'transactionalId': 'orders',
                                                    'enableIdempotence': False, 'acks': '1'}, context()))
        runtime.close_publishers()
        self.assertEqual((configs[0]['transactional.id'], configs[0]['enable.idempotence'], configs[0]['acks']), ('orders', True, 'all'))

    def test_many_waiting_sends_take_one_broker_round_trip(self):
        class Producer:
            """Confirms every record 100 ms after it was produced, inside poll() as librdkafka does."""
            def __init__(self, _config): self.pending, self.lock = [], threading.Lock()
            def produce(self, *_args, callback, **_kwargs):
                with self.lock: self.pending.append((time.perf_counter() + .1, callback))
            def poll(self, timeout):
                if timeout: time.sleep(min(timeout, .002))
                now = time.perf_counter()
                with self.lock:
                    due = [item for item in self.pending if item[0] <= now]
                    self.pending = [item for item in self.pending if item[0] > now]
                for _, callback in due: callback(None, SimpleNamespace(partition=lambda: 0, offset=lambda: 1, timestamp=lambda: (1, 1)))
            def flush(self, _timeout): return 0
        runtime = WorkflowRuntime()
        async def exercise():
            started = time.perf_counter()
            results = await asyncio.gather(*(runtime.messaging('kafka', {'resourceId': 'k', 'topic': 't', 'data': str(i), 'waitForDelivery': True},
                                                               context()) for i in range(100)))
            self.assertTrue(all(item['deliveryConfirmed'] for item in results))
            return time.perf_counter() - started
        with patch.dict(sys.modules, {'confluent_kafka': kafka_module(Producer)}):
            self.assertLess(asyncio.run(exercise()), 1.0)
        runtime.close_publishers()

    def test_the_confirmation_thread_ends_when_nothing_waits(self):
        producer = SimpleNamespace(poll=lambda timeout: time.sleep(min(timeout, .002)))
        poller = DeliveryPoller(producer)
        earlier = set(threading.enumerate())
        running = lambda: [item for item in threading.enumerate() if item.name == 'mina-kafka-confirm' and item not in earlier]
        with poller: self.assertEqual(len(running()), 1)
        poller.close()
        deadline = time.monotonic() + 3
        while running() and time.monotonic() < deadline: time.sleep(.01)
        self.assertEqual(running(), [])
        with poller: self.assertEqual(len(running()), 1)  # used again after an idle period


def definition(segments=80, fields=20):
    names = [f'E1TST{index:02d}' for index in range(segments)]
    return {'idocType': 'TEST01',
            'segments': [{'SEGMENTTYP': name, 'SEGMENTDEF': name.replace('E1', 'E2'), 'PARSEG': '', 'OCCMAX': '9'} for name in names],
            'fields': [{'SEGMENTTYP': name, 'FIELDNAME': f'F{index}', 'FIELD_POS': str(index + 1), 'BYTE_FIRST': str(64 + index * 5),
                        'BYTE_LAST': str(68 + index * 5), 'INTLEN': '5'} for name in names for index in range(fields)]}


class SapDefinitionTests(unittest.TestCase):
    def test_the_definition_of_an_idoc_type_is_prepared_once(self):
        selected = definition()
        rows = [{'SEGNAM': 'E2TST00', 'SEGNUM': '1', 'PSGNUM': '0', 'HLEVEL': '02', 'SDATA': 'AAAAABBBBB'}]
        cfg = {'selectedIdoc': selected, 'idocType': 'TEST01'}
        with patch.object(SapAdapter, '_segment_field_definitions', wraps=SapAdapter._segment_field_definitions) as index, \
                patch.object(SapAdapter, '_schema', wraps=SapAdapter._schema) as schema:
            for _ in range(5):
                tree = SapAdapter._idoc_structured_tree({'control': {'DOCNUM': '1'}, 'data': rows}, 'TEST01',
                                                        selected['fields'], selected['segments'], None, 'utf-8')
                value = SapAdapter._normalize_idoc_arrays(SapAdapter._xml_to_json(tree), cfg)
            self.assertEqual(index.call_count, 1)
            self.assertEqual(schema.call_count, 1)
        segment = value['IDOC']['E1TST00']
        segment = segment[0] if isinstance(segment, list) else segment
        self.assertEqual((segment['F0'], segment['F1']), ('AAAAA', 'BBBBB'))

    def test_a_changed_definition_is_not_served_from_the_old_one(self):
        first, second = definition(1, 2), definition(1, 2)
        second['fields'][0]['FIELDNAME'] = 'RENAMED'
        rows = [{'SEGNAM': 'E2TST00', 'SEGNUM': '1', 'PSGNUM': '0', 'HLEVEL': '02', 'SDATA': 'AAAAABBBBB'}]
        names = []
        for item in (first, second, first):
            tree = SapAdapter._idoc_structured_tree({'control': {}, 'data': rows}, 'TEST01', item['fields'], item['segments'], None, 'utf-8')
            names.append([child.tag for child in tree.find('IDOC/E1TST00')])
        self.assertEqual(names, [['F0', 'F1'], ['RENAMED', 'F1'], ['F0', 'F1']])


class ParallelBranchTests(unittest.TestCase):
    def test_branch_copies_are_independent_and_equal(self):
        from decimal import Decimal
        for value in ({'a': [1, {'b': 'ü'}], 'n': None}, {'price': Decimal('1.10'), 'rows': [{'x': 1}]}, 'text', b'raw'):
            copied = snapshot_value(value)
            self.assertEqual(copied, copy.deepcopy(value))
            if isinstance(value, dict):
                copied['new'] = 1
                self.assertNotIn('new', value)


class IdocStepCostTests(unittest.TestCase):
    """The faster copy, XML text and escaping give exactly what the generic ones did."""
    def test_parsed_idoc_snapshots_keep_shared_branches_and_isolate_the_job(self):
        import copy
        from decimal import Decimal
        from app.flow_graph import snapshot_value
        from app.sap import _IdocMapping
        document = {'IDOC': {'E1EDP01': [{'POSEX': '10'}, {'POSEX': '20'}]}}
        parsed = _IdocMapping({'ORDERS05': document}, document)
        result = _IdocMapping({'SAPIDoc': parsed, 'format': 'JSON'}, {'ORDERS05': document})
        for duplicate in (copy.deepcopy, snapshot_value):
            copied = duplicate(result)
            self.assertEqual(copied, result)
            self.assertIs(type(copied['SAPIDoc']), _IdocMapping)
            self.assertIs(copied['ORDERS05'], copied['SAPIDoc']['ORDERS05'])
            self.assertIs(copied['SAPIDoc']['IDOC'], copied['ORDERS05']['IDOC'])
            copied['ORDERS05']['IDOC']['E1EDP01'].clear()
            self.assertEqual(len(document['IDOC']['E1EDP01']), 2)
        exact = {'IDOC': {'amount': Decimal('1.50')}}  # not a JSON value: the generic copy
        copied = copy.deepcopy(_IdocMapping({'T': exact}, exact))
        self.assertEqual(copied['T']['IDOC']['amount'], Decimal('1.50'))
        self.assertIs(copied['IDOC'], copied['T']['IDOC'])
        self.assertIsNot(copied['T'], exact)

    def test_listener_xml_equals_the_standard_serializer(self):
        from xml.etree import ElementTree as ET
        from app.sap import _idoc_text
        for text in ('<A/>', '<A SEGMENT="1"><B>x &amp; &lt;y&gt; "q" \u00fc\n</B><C/><D SEGMENT="1"><E> </E></D></A>', '<A>t<B/></A>'):
            root = ET.fromstring(text)
            self.assertEqual(_idoc_text(root), ET.tostring(root, encoding='unicode'))

    def test_java_property_escaping(self):
        from app.java_bridge import _escape_property
        self.assertEqual(_escape_property('a=b: #!\\\n\r\t\f\u00fc'), 'a\\=b\\:\\ \\#\\!\\\\\\n\\r\\t\\f\u00fc')
        self.assertEqual((_escape_property(None), _escape_property(5)), ('', '5'))


if __name__ == '__main__':
    unittest.main()
