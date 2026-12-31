"""SAP: IDoc text that must survive, sessions and workers that must not be cut off, one listener per program ID."""
import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from app.java_bridge import SapJcoWorker
from app.sap import SapAdapter

FAKE_JVM = r'''
import base64, json, sys, time
print(json.dumps({"event": "ready", "ok": True}), flush=True)
log = open(sys.argv[1], "a")
for line in sys.stdin:
    part = line.rstrip("\n").split("\t")
    body = base64.b64decode(part[2]).decode() if len(part) > 2 else ""
    name = dict(item.split("=", 1) for item in body.splitlines() if "=" in item).get("functionName", "")
    log.write(part[0] + " " + name + "\n"); log.flush()
    if part[0] == "stop": break
    if name.startswith("SLOW"): time.sleep(float(name[4:].replace("_", ".")))
    more = ',"exports":{"AMOUNT":12345678901234567.89}' if part[0] == "call" else ',"committed":true' if part[0] == "commit" else ""
    print('{"ok":true,"requestId":"' + part[1] + '"' + more + "}", flush=True)
'''
CONNECTION = {'mode': 'external', 'client': '100', 'username': 'U', 'password': 'P', 'applicationServerHost': 'h', 'systemNumber': '00'}


def field(segment, name, start, length):
    return {'SEGMENTTYP': segment, 'FIELDNAME': name, 'BYTE_FIRST': str(start + 64), 'BYTE_LAST': str(start + 63 + length), 'INTLEN': str(length)}


ORDERS = {'idocType': 'ORDERS05', 'segments': [{'SEGMENTTYP': 'E1EDP01', 'SEGMENTDEF': 'E2EDP01007', 'HLEVEL': '02'},
                                               {'SEGMENTTYP': 'E1EDKT2', 'SEGMENTDEF': 'E2EDKT2001', 'HLEVEL': '02'}],
          'fields': [field('E1EDP01', 'POSEX', 0, 6), field('E1EDP01', 'MENGE', 6, 15), field('E1EDKT2', 'TDLINE', 0, 70)]}
CONFIG = {'idocType': 'ORDERS05', 'selectedIdoc': ORDERS, 'idocOutputMode': 'JSON'}


def order(number, more='', extra=''):
    return (f'<ORDERS05><IDOC><EDI_DC40><TABNAM>EDI_DC40</TABNAM><DOCNUM>{number}</DOCNUM><IDOCTYP>ORDERS05</IDOCTYP></EDI_DC40>'
            f'<E1EDP01 SEGMENT="1"><POSEX>100010</POSEX>{extra}<MENGE>12.000</MENGE></E1EDP01>{more}</IDOC></ORDERS05>')


class IdocTests(unittest.TestCase):
    def setUp(self):
        self.adapter = SapAdapter()

    def idoc(self, source, config=CONFIG):
        return self.adapter.execute('idoc_parser', config, source)['SAPIDoc']['ORDERS05']['IDOC']

    def test_a_short_document_number_stays_out_of_the_fields(self):
        for number in ('100', '0000000000000100'):
            raw = self.adapter.execute('idoc_renderer', CONFIG, order(number))['rawIDoc']
            self.assertEqual(self.idoc(raw)['E1EDP01'][0]['POSEX'], '100010')

    def test_a_field_that_holds_the_document_number_keeps_it(self):
        definition = {'idocType': 'ORDERS05', 'segments': [{'SEGMENTTYP': 'Z1REF', 'SEGMENTDEF': 'Z2REF000', 'HLEVEL': '02'}],
                      'fields': [field('Z1REF', 'DOCREF', 0, 16), field('Z1REF', 'KIND', 16, 4)]}
        rows = {'control': {'DOCNUM': '0000000000004711'}, 'data': [{'SEGNAM': 'Z2REF000', 'DOCNUM': '0000000000004711', 'SEGNUM': '1',
                                                                    'PSGNUM': '0', 'HLEVEL': '02', 'SDATA': '0000000000004711ABCD'}]}
        segment = self.idoc(rows, {**CONFIG, 'selectedIdoc': definition})['Z1REF'][0]
        self.assertEqual((segment['DOCREF'], segment['KIND']), ('0000000000004711', 'ABCD'))

    def test_leading_blanks_survive_a_round_trip(self):
        text = '<E1EDKT2 SEGMENT="1"><TDLINE>   indented</TDLINE></E1EDKT2>'
        raw = self.adapter.execute('idoc_renderer', CONFIG, order('0000000000000999', text))['rawIDoc']
        self.assertEqual(self.idoc(raw)['E1EDKT2'][0]['TDLINE'], '   indented')

    def test_json_text_is_read_like_the_object(self):
        raw = self.adapter.execute('idoc_renderer', CONFIG, order('0000000000000999'))['rawIDoc']
        self.assertEqual(self.idoc(json.dumps(raw)), self.idoc(raw))

    def test_a_value_without_a_field_is_reported(self):
        source = order('0000000000000999', '<Z1EXT SEGMENT="1"><ZFIELD>IMPORTANT</ZFIELD></Z1EXT>', '<MENGEX>lost</MENGEX>')
        warnings = []
        self.adapter.execute('idoc_renderer', {**CONFIG, '_activityWarnings': warnings}, source)
        self.assertIn('MENGEX', str(warnings))
        with self.assertRaises(Exception) as caught:
            self.adapter.execute('post_idoc', {**CONFIG, 'mode': 'external', 'longValuePolicy': 'Fail'}, source)
        self.assertEqual(caught.exception.code, 'UNKNOWN_FIELD')
        self.assertIn('Z1EXT', str(caught.exception))

    def test_extensions_are_listed_beside_their_basic_type(self):
        rows = {'tables': {'PT_IDOCTYPES': [{'IDOCTYP': 'ORDERS05', 'DESCRP': 'basic'}, {'IDOCTYP': 'ORDERS05', 'CIMTYP': 'ZORDEXT', 'DESCRP': 'ext'}]}}
        with patch.object(self.adapter, '_jco_call', return_value=rows):
            self.assertEqual([item['extensionType'] for item in self.adapter.list_idocs({'mode': 'external'})], ['', 'ZORDEXT'])


class WorkerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder, self.logs = Path(folder.name), []
        (self.folder / 'jvm.py').write_text(FAKE_JVM, encoding='utf-8')
        def start(config, values):
            log = self.folder / f'{len(self.logs)}.log'
            self.logs.append(log)
            process = subprocess.Popen([sys.executable, str(self.folder / 'jvm.py'), str(log)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, bufsize=1)
            return SapJcoWorker(process, log.with_suffix('.descriptor'), ['fake'])
        patcher = patch('app.sap.start_sap_worker', side_effect=start)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.adapter = SapAdapter()
        self.addCleanup(self.adapter.close_all)

    def call(self, name, **config):
        return self.adapter.execute('invoke_rfc_bapi', {**CONNECTION, 'functionName': name, **config}, {})

    def parallel(self, *plan):
        results = {}
        def run(name, config):
            started = time.monotonic()
            try:
                self.call(name, **config); outcome = 'ok'
            except Exception as error:
                outcome = str(error)
            results[name] = outcome, time.monotonic() - started
        threads = []
        for delay, name, config in plan:
            time.sleep(delay)
            threads.append(threading.Thread(target=run, args=(name, config)))
            threads[-1].start()
        for thread in threads:
            thread.join()
        return results

    def test_short_calls_use_the_idle_worker(self):
        self.call('WARM')
        results = self.parallel((0, 'SLOW2', {}), (.3, 'Q1', {'timeout': 1200}), (.2, 'Q2', {'timeout': 1200}))
        self.assertEqual({name: outcome for name, (outcome, _) in results.items()}, dict.fromkeys(('SLOW2', 'Q1', 'Q2'), 'ok'))
        self.assertLess(max(results[name][1] for name in ('Q1', 'Q2')), 1.2)

    def test_the_pool_limit_never_ends_a_running_call(self):
        limits = {'maximumOutboundPools': 1, 'outboundWorkerCount': 1}
        results = self.parallel((0, 'SLOW1_5', limits), (.6, 'OTHER', {**limits, 'username': 'U2'}))
        self.assertEqual([outcome for outcome, _ in results.values()], ['ok', 'ok'])

    def test_a_session_survives_a_call_longer_than_its_idle_time(self):
        self.adapter.execute('dynamic_connection', {**CONNECTION, 'sessionID': 'S1', 'transactional': True, 'contextTimeout': 1000}, {})
        self.call('SLOW1_5', sessionID='S1')
        closed = self.adapter.execute('dynamic_connection', {**CONNECTION, 'sessionID': 'S1', 'terminateConnection': True, 'commitOnTerminate': True}, {})
        self.assertTrue(closed['committed'])

    def test_closing_an_unknown_session_with_a_commit_fails(self):
        with self.assertRaises(Exception) as caught:
            self.adapter.execute('dynamic_connection', {**CONNECTION, 'sessionID': 'gone', 'terminateConnection': True, 'commitOnTerminate': True}, {})
        self.assertEqual(caught.exception.code, 'SESSION_NOT_FOUND')

    def test_amounts_keep_every_digit(self):
        self.assertEqual(self.call('PRICE')['exports']['AMOUNT'], Decimal('12345678901234567.89'))


class ListenerTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_second_starter_cannot_take_the_idocs_of_the_first(self):
        class Fake:
            def __init__(self):
                self.events, self.closed, self.process = asyncio.Queue(), False, types.SimpleNamespace(poll=lambda: None)
                self.events.put_nowait({'event': 'listening'})
            async def next_event(self, timeout=None): return await self.events.get()
            def close(self): self.closed = True
        started = []
        def start(config, values):
            started.append(Fake())
            return started[-1]
        adapter = SapAdapter()
        base = {**CONNECTION, 'programId': 'PRG', 'gatewayHost': 'gw', 'gatewayService': 'sapgw00', 'operation': 'idoc_listener'}
        orders, articles = {**base, 'idocType': 'ORDERS05', '_listenerOwner': 'a'}, {**base, 'idocType': 'MATMAS05', '_listenerOwner': 'b'}
        with patch('app.sap.start_sap_listener', start):
            await adapter.receive_idoc(orders)
            with self.assertRaises(Exception) as caught:
                await adapter.receive_idoc(articles)
            self.assertEqual(caught.exception.code, 'LISTENER_IN_USE')
            adapter.stop_listener(articles, 'b')
            self.assertFalse(started[0].closed)
            adapter.stop_listener(orders, 'a')
            self.assertTrue(started[0].closed)
            await adapter.receive_idoc(articles)  # free again
        self.assertEqual(len(started), 2)


if __name__ == '__main__':
    unittest.main()
