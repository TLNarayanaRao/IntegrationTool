"""Deep audit regressions for the 13 SAP activities (no live SAP system).

JCo is faked at the worker boundary (start_sap_worker / SapJcoWorker.request),
as the other SAP tests do. The Java bridge's JCo error mapping, BAPI RETURN
check and table conversion are exercised against JCo test doubles in
tests/fixtures/sapjco when a JDK is available.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import json
from pathlib import Path
from unittest.mock import Mock, patch

from app.faults import RuntimeFault
from app.java_bridge import JavaBridgeError, SapJcoListener, SapJcoWorker
from app.retry_policy import matches_fault
from app.sap import (SAP_FAULT_TYPES, SapAdapter, SapConfigurationError, SapFault, _call_timeout,
                     sap_fault_from_bridge)

EXTERNAL = {'mode': 'external', 'client': '100', 'username': 'RFC_USER', 'password': 'S3cr3t!pw',
            'applicationServerHost': 'sap.example.test', 'systemNumber': '00', 'outboundWorkerCount': 1}


class FakeWorker:
    def __init__(self, result=None, fail=None):
        self.process = Mock(); self.process.poll.return_value = None
        self.result, self.fail, self.closed, self.calls, self.timeouts = result, fail, False, [], []

    def request(self, action, values=None, timeout=35):
        self.calls.append(dict(values or {})); self.timeouts.append(timeout)
        if self.fail: raise self.fail
        return dict(self.result or {'ok': True, 'exports': {}})

    def close(self): self.closed = True


def bridge_error(message, **response):
    error = JavaBridgeError(message)
    error.response = {'ok': False, 'message': message, **response}
    return error


# --- Realistic ORDERS05 flat IDoc (EDI_DC40 + EDI_DD40) ---------------------
CONTROL_LAYOUT = [('TABNAM', 10), ('MANDT', 3), ('DOCNUM', 16), ('DOCREL', 4), ('STATUS', 2), ('DIRECT', 1), ('OUTMOD', 1),
                  ('EXPRSS', 1), ('TEST', 1), ('IDOCTYP', 30), ('CIMTYP', 30), ('MESTYP', 30), ('MESCOD', 3), ('MESFCT', 3),
                  ('STD', 1), ('STDVRS', 6), ('STDMES', 6), ('SNDPOR', 10), ('SNDPRT', 2), ('SNDPFC', 2), ('SNDPRN', 10)]
ORDERS05 = {
    'idocType': 'ORDERS05',
    'segments': [
        {'SEGMENTTYP': 'E1EDK01', 'SEGMENTDEF': 'E2EDK01005', 'HLEVEL': '02'},
        {'SEGMENTTYP': 'E1EDP01', 'SEGMENTDEF': 'E2EDP01007', 'HLEVEL': '02'},
        {'SEGMENTTYP': 'E1EDP19', 'SEGMENTDEF': 'E2EDP19003', 'HLEVEL': '03'},
    ],
    'fields': [
        {'SEGMENTTYP': 'E1EDK01', 'FIELDNAME': 'CURCY', 'BYTE_FIRST': '000064', 'BYTE_LAST': '000066', 'INTLEN': '000003'},
        {'SEGMENTTYP': 'E1EDK01', 'FIELDNAME': 'BELNR', 'BYTE_FIRST': '000067', 'BYTE_LAST': '000101', 'INTLEN': '000035'},
        {'SEGMENTTYP': 'E1EDP01', 'FIELDNAME': 'POSEX', 'BYTE_FIRST': '000064', 'BYTE_LAST': '000069', 'INTLEN': '000006'},
        {'SEGMENTTYP': 'E1EDP01', 'FIELDNAME': 'MENGE', 'BYTE_FIRST': '000070', 'BYTE_LAST': '000084', 'INTLEN': '000015'},
        {'SEGMENTTYP': 'E1EDP19', 'FIELDNAME': 'QUALF', 'BYTE_FIRST': '000064', 'BYTE_LAST': '000066', 'INTLEN': '000003'},
        {'SEGMENTTYP': 'E1EDP19', 'FIELDNAME': 'KTEXT', 'BYTE_FIRST': '000067', 'BYTE_LAST': '000086', 'INTLEN': '000020'},
    ],
}


def control_record(**values) -> str:
    defaults = {'TABNAM': 'EDI_DC40', 'MANDT': '100', 'DOCNUM': '0000000000004711', 'DOCREL': '740', 'STATUS': '30',
                'DIRECT': '1', 'OUTMOD': '2', 'IDOCTYP': 'ORDERS05', 'MESTYP': 'ORDERS', 'SNDPOR': 'SAPQ01',
                'SNDPRT': 'LS', 'SNDPRN': 'Q01CLNT100', **values}
    return ''.join(str(defaults.get(name, '')).ljust(width)[:width] for name, width in CONTROL_LAYOUT).ljust(524)


def data_record(segnam: str, segnum: int, psgnum: int, hlevel: str, sdata: str) -> str:
    return (segnam.ljust(30) + '100' + '0000000000004711' + str(segnum).zfill(6) + str(psgnum).zfill(6) + hlevel
            + sdata.ljust(1000))


def orders05_flat(levels=('02', '02', '03'), item_text='Schraube M8') -> str:
    return '\n'.join([
        control_record(),
        data_record('E2EDK01005', 1, 0, levels[0], 'EUR' + '4500012345'.ljust(35)),
        data_record('E2EDP01007', 2, 0, levels[1], '000010' + '12.000'.ljust(15)),
        data_record('E2EDP19003', 3, 2, levels[2], '002' + item_text.ljust(20)),
    ])


class SapFaultModelTests(unittest.TestCase):
    def assertFault(self, error, fault_type, code=None):
        self.assertIsInstance(error, SapFault)
        self.assertIsInstance(error, RuntimeFault)
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual(error.fault_type, fault_type)
        self.assertIn(fault_type, SAP_FAULT_TYPES)
        if code is not None: self.assertEqual(error.code, code)

    def test_jco_exception_groups_map_to_documented_types(self):
        cases = [
            (bridge_error('Table not available', errorType='com.sap.conn.jco.AbapException', sapErrorGroup='JCO_ERROR_ABAP_EXCEPTION',
                          sapErrorKey='TABLE_NOT_AVAILABLE'), 'SAP_ABAP_EXCEPTION', 'TABLE_NOT_AVAILABLE'),
            (bridge_error('Name or password is incorrect', errorType='com.sap.conn.jco.JCoException', sapErrorGroup='JCO_ERROR_LOGON_FAILURE'),
             'SAP_LOGON', 'JCO_ERROR_LOGON_FAILURE'),
            # Older bridges: only the class name and JCo's "(group) NAME: text" message.
            (bridge_error('(102) JCO_ERROR_COMMUNICATION: Connect to SAP gateway failed', errorType='com.sap.conn.jco.JCoException'),
             'SAP_COMMUNICATION', 'JCO_ERROR_COMMUNICATION'),
            (bridge_error('(123) JCO_ERROR_ABAP_EXCEPTION: NOT_FOUND', errorType='com.sap.conn.jco.JCoException'),
             'SAP_ABAP_EXCEPTION', 'NOT_FOUND'),
            (bridge_error('(104) JCO_ERROR_SYSTEM_FAILURE: ABAP runtime error', errorType='com.sap.conn.jco.JCoException'),
             'SAP_RFC_ERROR', 'JCO_ERROR_SYSTEM_FAILURE'),
            (bridge_error('com/sap/conn/jco/JCo', errorType='java.lang.NoClassDefFoundError'), 'SAP_CONFIGURATION', 'JCO_LIBRARY'),
            (bridge_error('(106) JCO_ERROR_RESOURCE: Destination ABC does not exist', errorType='com.sap.conn.jco.JCoException',
                          sapErrorGroup='JCO_ERROR_DESTINATION_DATA_INVALID'), 'SAP_CONFIGURATION', 'JCO_ERROR_DESTINATION_DATA_INVALID'),
            (bridge_error('Z_MISSING: function was not found', errorType='java.lang.IllegalArgumentException'),
             'SAP_CONFIGURATION', 'FUNCTION_METADATA'),
        ]
        for error, fault_type, code in cases:
            with self.subTest(fault_type=fault_type, code=code):
                fault = sap_fault_from_bridge(error)
                self.assertFault(fault, fault_type, code)
                # The class SAP failures were raised as before typed faults.
                self.assertEqual(fault.cause, 'RuntimeError')

    def test_bridge_failures_without_a_response(self):
        timed_out = JavaBridgeError('SAP JCo worker request timed out after 2.5 seconds'); timed_out.timed_out = True
        self.assertFault(sap_fault_from_bridge(timed_out), 'SAP_TIMEOUT', 'CALL_TIMEOUT')
        self.assertFault(sap_fault_from_bridge(JavaBridgeError('SAP JCo worker startup timed out')), 'SAP_CONNECTION', 'WORKER_STARTUP')
        self.assertFault(sap_fault_from_bridge(JavaBridgeError('Java runtime is unavailable')), 'SAP_CONFIGURATION', 'JAVA_RUNTIME')
        self.assertFault(sap_fault_from_bridge(JavaBridgeError('SAP JCo worker exited')), 'SAP_CONNECTION', 'BRIDGE_UNAVAILABLE')

    def test_invoke_raises_abap_exception_with_cause_and_retry_compatibility(self):
        adapter = SapAdapter()
        worker = FakeWorker(fail=bridge_error('Material not found', errorType='com.sap.conn.jco.AbapException',
                                              sapErrorGroup='JCO_ERROR_ABAP_EXCEPTION', sapErrorKey='NOT_FOUND',
                                              sapMessageClass='M3', sapMessageNumber='305'))
        with patch('app.sap.start_sap_worker', return_value=worker):
            with self.assertRaises(SapFault) as raised:
                adapter.execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'BAPI_MATERIAL_GET_DETAIL'}, {'MATERIAL': 'X'})
        fault = raised.exception
        self.assertFault(fault, 'SAP_ABAP_EXCEPTION', 'NOT_FOUND')
        self.assertEqual(fault.details['messageClass'], 'M3')
        self.assertIsInstance(fault.__cause__, JavaBridgeError)
        # Retry and Catch rules written for the old class names keep matching.
        for name in ('SAP_ABAP_EXCEPTION', 'NOT_FOUND', 'JavaBridgeError', 'RuntimeError'):
            self.assertTrue(matches_fault({name}, fault), name)
        self.assertFalse(matches_fault({'SAP_LOGON'}, fault))
        self.assertFalse(worker.closed, 'an answered call keeps its worker')

    def test_configuration_errors_are_value_errors_too(self):
        adapter = SapAdapter()
        for operation, cfg, code in [
            ('invoke_rfc_bapi', {**EXTERNAL}, 'FUNCTION_NAME'),
            ('read_table', {**EXTERNAL}, 'TABLE_NAME'),
            ('read_table', {**EXTERNAL, 'tableName': 'MARA', 'rowCount': 'ten'}, 'ROW_LIMITS'),
            ('read_table', {**EXTERNAL, 'tableName': 'MARA', 'delimiter': '||'}, 'DELIMITER'),
            ('idoc_acknowledgment', {**EXTERNAL}, 'FUNCTION_NAME'),
        ]:
            with self.subTest(operation=operation, code=code), patch('app.sap.start_sap_worker') as start:
                with self.assertRaises(SapConfigurationError) as raised:
                    adapter.execute(operation, cfg, {})
                self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_CONFIGURATION', code))
                self.assertIsInstance(raised.exception, ValueError)
                start.assert_not_called()
        # The existing message is kept for the earlier regression tests.
        with self.assertRaisesRegex(RuntimeError, 'whole numbers'):
            adapter.execute('read_table', {**EXTERNAL, 'tableName': 'MARA', 'rowSkip': 'x'}, {})

    def test_idoc_parse_and_render_faults(self):
        adapter = SapAdapter()
        with self.assertRaises(SapFault) as raised:
            adapter.execute('idoc_parser', {'mode': 'mock', 'idocType': 'ORDERS05'}, '<ORDERS05><IDOC>')
        self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_IDOC_PARSE', 'MALFORMED_XML'))
        with self.assertRaises(SapFault) as raised:
            adapter.execute('idoc_parser', {'mode': 'mock', 'idocType': 'DESADV01'},
                            '<ORDERS05><IDOC><EDI_DC40><IDOCTYP>ORDERS05</IDOCTYP></EDI_DC40></IDOC></ORDERS05>')
        self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_IDOC_PARSE', 'IDOC_TYPE_MISMATCH'))
        # A saved "false" string disables the type check like the boolean.
        adapter.execute('idoc_parser', {'mode': 'mock', 'idocType': 'DESADV01', 'validateIdocType': 'false'},
                        '<ORDERS05><IDOC><EDI_DC40><IDOCTYP>ORDERS05</IDOCTYP></EDI_DC40></IDOC></ORDERS05>')
        with self.assertRaises(SapFault) as raised:
            adapter.execute('idoc_renderer', {'mode': 'mock', 'idocType': 'ORDERS05'},
                            '<ORDERS05><IDOC><E1/></IDOC><IDOC><E1/></IDOC></ORDERS05>')
        self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_IDOC_RENDER', 'MULTIPLE_IDOCS'))
        with self.assertRaises(SapConfigurationError) as raised:
            adapter.execute('idoc_parser', {'mode': 'mock', 'idocEncoding': 'no-such-codec'}, orders05_flat().encode())
        self.assertEqual(raised.exception.code, 'ENCODING')


class SapBapiReturnTests(unittest.TestCase):
    failed = {'ok': True, 'exports': {'RETURN': {'TYPE': 'E', 'ID': 'BAPI', 'NUMBER': '001', 'MESSAGE': 'Customer 42 is blocked'}},
              'tables': {}}

    def test_default_off_returns_the_business_error_unchanged(self):
        worker = FakeWorker(result=self.failed)
        with patch('app.sap.start_sap_worker', return_value=worker):
            result = SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'BAPI_SALESORDER_CREATEFROMDAT2'}, {})
        self.assertEqual(result['exports']['RETURN']['TYPE'], 'E')
        self.assertNotIn('failOnBapiReturnError', worker.calls[-1])

    def test_opt_in_raises_sap_bapi_return_for_e_and_a_rows(self):
        for rows in ({'exports': {'RETURN': self.failed['exports']['RETURN']}},
                     {'tables': {'RETURN': [{'TYPE': 'S', 'MESSAGE': 'ok'}, {'TYPE': 'A', 'ID': 'V1', 'NUMBER': '311', 'MESSAGE': 'Abort'}]}}):
            worker = FakeWorker(result={'ok': True, **rows})
            with self.subTest(rows=rows), patch('app.sap.start_sap_worker', return_value=worker):
                with self.assertRaises(SapFault) as raised:
                    SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'BAPI_X', 'failOnBapiReturnError': 'true',
                                                             'autoCommit': True}, {})
                fault = raised.exception
                self.assertEqual(fault.fault_type, 'SAP_BAPI_RETURN')
                self.assertIn(fault.code, ('BAPI/001', 'V1/311'))
                self.assertIn(fault.details['message'], ('Customer 42 is blocked', 'Abort'))
                self.assertEqual(worker.calls[-1]['failOnBapiReturnError'], 'true')
        # Warnings and success messages never fail the call.
        worker = FakeWorker(result={'ok': True, 'tables': {'RETURN': [{'TYPE': 'W', 'MESSAGE': 'warn'}]}})
        with patch('app.sap.start_sap_worker', return_value=worker):
            SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'BAPI_X', 'failOnBapiReturnError': True}, {})

    def test_dynamic_session_rolls_back_instead_of_committing_a_failed_return(self):
        adapter = SapAdapter()
        worker = object.__new__(SapJcoWorker)
        worker.process = Mock(); worker.process.poll.return_value = None
        actions = []
        def request(action, *args, **kwargs):
            actions.append(action)
            return dict(self.failed) if action == 'call' else {'ok': True}
        worker.request = Mock(side_effect=request); worker.close = Mock()
        adapter.sessions['luw-1'] = {'config': dict(EXTERNAL), 'worker': worker, 'transactional': True, 'expiresAt': time.monotonic() + 60}
        with self.assertRaises(SapFault):
            adapter.execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'BAPI_X', 'sessionID': 'luw-1', 'contextEnd': True,
                                                'autoCommit': True, 'failOnBapiReturnError': True}, {})
        self.assertEqual(actions, ['call', 'rollback'])
        self.assertNotIn('luw-1', adapter.sessions)


class SapTimeoutAndProtocolTests(unittest.TestCase):
    def test_editor_timeout_in_milliseconds_is_the_worker_deadline(self):
        self.assertEqual(_call_timeout({'timeout': 2500}), 2.5)
        self.assertEqual(_call_timeout({'timeout': '0', 'timeoutSeconds': 10}), 15)
        self.assertEqual(_call_timeout({}), 35)
        with self.assertRaises(SapConfigurationError): _call_timeout({'timeout': 'soon'})
        with self.assertRaises(SapConfigurationError): _call_timeout({'timeout': -1})
        worker = FakeWorker()
        with patch('app.sap.start_sap_worker', return_value=worker):
            SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'STFC_CONNECTION', 'timeout': 2500}, {})
            SapAdapter().execute('read_table', {**EXTERNAL, 'tableName': 'T000', 'timeout': 4000}, {})
        self.assertEqual(worker.timeouts, [2.5, 4.0])

    def test_worker_timeout_is_sap_timeout_and_evicts_the_worker(self):
        timed_out = JavaBridgeError('SAP JCo worker request timed out after 2.5 seconds'); timed_out.timed_out = True
        worker = FakeWorker(fail=timed_out)
        with patch('app.sap.start_sap_worker', return_value=worker):
            with self.assertRaises(SapFault) as raised:
                SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'STFC_CONNECTION', 'timeout': 2500}, {})
        self.assertEqual(raised.exception.fault_type, 'SAP_TIMEOUT')
        self.assertTrue(worker.closed)

    def test_bgrfc_is_rejected_instead_of_running_as_synchronous_rfc(self):
        for mode in ('external', 'mock'):
            with self.subTest(mode=mode), patch('app.sap.start_sap_worker') as start:
                with self.assertRaises(SapConfigurationError) as raised:
                    SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'mode': mode, 'functionName': 'Z_BG', 'invocationProtocol': 'bgRFC'}, {})
                self.assertEqual(raised.exception.code, 'BGRFC_UNSUPPORTED')
                start.assert_not_called()
        with self.assertRaises(SapConfigurationError):
            SapAdapter()._jco_call({**EXTERNAL, 'transactionProtocol': 'bgrfc'}, 'Z_BG')

    def test_trfc_and_qrfc_invocation_protocols_still_map(self):
        worker = FakeWorker()
        with patch('app.sap.start_sap_worker', return_value=worker):
            SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'Z_T', 'invocationProtocol': 'tRFC'}, {})
            self.assertEqual(worker.calls[-1]['transactionProtocol'], 'trfc')
            SapAdapter().execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'Z_T', 'idocInputMode': 'tRFC'}, {})
            self.assertEqual(worker.calls[-1]['transactionProtocol'], 'srfc')


class SapIdocFormatTests(unittest.TestCase):
    def parse(self, raw, **cfg):
        return SapAdapter().execute('idoc_parser', {'mode': 'mock', 'idocType': 'ORDERS05', 'selectedIdoc': ORDERS05,
                                                   'idocRecordDelimiter': '\\n', 'idocOutputMode': 'JSON', **cfg}, raw)

    def render(self, payload, selected=ORDERS05, **cfg):
        return SapAdapter().execute('idoc_renderer', {'mode': 'mock', 'idocType': 'ORDERS05', 'selectedIdoc': selected, **cfg}, payload)

    def test_flat_orders05_round_trips_hlevel_02_03(self):
        parsed = self.parse(orders05_flat().encode('utf-8'))
        idoc = parsed['SAPIDoc']['IDOC']
        self.assertEqual(idoc['EDI_DC40']['MESTYP'], 'ORDERS')
        self.assertEqual(idoc['EDI_DC40']['DIRECT'], '1')
        self.assertEqual(idoc['EDI_DC40']['SNDPRN'], 'Q01CLNT100')
        items = idoc['E1EDP01'] if isinstance(idoc['E1EDP01'], list) else [idoc['E1EDP01']]
        nested = items[0]['E1EDP19']
        nested = nested if isinstance(nested, list) else [nested]
        self.assertEqual(nested[0]['KTEXT'], 'Schraube M8')
        rows = self.render(parsed['SAPIDoc'])['rawIDoc']['data']
        self.assertEqual([(row['SEGNAM'], row['PSGNUM'], row['HLEVEL']) for row in rows],
                         [('E2EDK01005', '0', '02'), ('E2EDP01007', '0', '02'), ('E2EDP19003', '2', '03')])
        # Without HLEVEL metadata the EDI_DD40 convention (top level 02) still applies.
        bare = {**ORDERS05, 'segments': [{key: value for key, value in segment.items() if key != 'HLEVEL'} for segment in ORDERS05['segments']]}
        self.assertEqual([row['HLEVEL'] for row in self.render(parsed['SAPIDoc'], bare)['rawIDoc']['data']], ['02', '02', '03'])

    def test_legacy_top_level_01_files_still_parse(self):
        parsed = self.parse(orders05_flat(levels=('01', '01', '02')).encode('utf-8'))
        items = parsed['SAPIDoc']['IDOC']['E1EDP01']
        item = items[0] if isinstance(items, list) else items
        self.assertIn('E1EDP19', item)

    def test_utf8_sdata_offsets_count_characters_like_a_unicode_sap_system(self):
        parsed = self.parse(orders05_flat(item_text='Größe Ü-Bügel').encode('utf-8'), idocEncoding='UTF-8')
        items = parsed['SAPIDoc']['IDOC']['E1EDP01']
        nested = (items[0] if isinstance(items, list) else items)['E1EDP19']
        nested = nested[0] if isinstance(nested, list) else nested
        self.assertEqual((nested['QUALF'], nested['KTEXT']), ('002', 'Größe Ü-Bügel'))
        rows = self.render(parsed['SAPIDoc'], idocEncoding='UTF-8')['rawIDoc']['data']
        self.assertEqual(rows[2]['SDATA'][3:23].rstrip(), 'Größe Ü-Bügel')
        # A legacy code page still counts bytes.
        parsed = self.parse(orders05_flat(item_text='Größe').encode('windows-1252'), idocEncoding='windows-1252')
        nested = parsed['SAPIDoc']['IDOC']['E1EDP01']
        nested = (nested[0] if isinstance(nested, list) else nested)['E1EDP19']
        self.assertEqual((nested[0] if isinstance(nested, list) else nested)['KTEXT'], 'Größe')

    def test_edi_ds40_status_records_are_not_segments(self):
        status = ('EDI_DS40'.ljust(10) + '100' + '0000000000004711' + '20240115' + '101500' + '1'.zfill(16)
                  + '20240115' + '101500' + '53').ljust(200)
        raw = orders05_flat() + '\n' + status
        flat = SapAdapter._parse_flat_idoc(raw.encode('utf-8'), {'idocRecordDelimiter': '\\n'}, ORDERS05['fields'], ORDERS05['segments'])
        self.assertEqual([row['SEGNAM'] for row in flat['data']], ['E2EDK01005', 'E2EDP01007', 'E2EDP19003'])
        self.assertEqual(flat['status'][0]['STATUS'], '53')
        self.parse(raw.encode('utf-8'))

    def test_post_idoc_completes_an_inbound_control_record_and_accepts_renderer_output(self):
        rendered = self.render('<ORDERS05><IDOC><EDI_DC40><MANDT>100</MANDT><IDOCTYP>ORDERS05</IDOCTYP><MESTYP>ORDERS</MESTYP></EDI_DC40>'
                               '<E1EDK01 SEGMENT="1"><CURCY>EUR</CURCY></E1EDK01></IDOC></ORDERS05>')
        adapter = SapAdapter()
        with patch.object(adapter, '_jco_call', return_value={'ok': True}) as send:
            adapter.execute('post_idoc', {'mode': 'external', 'idocType': 'ORDERS05', 'selectedIdoc': ORDERS05}, rendered)
        tables = send.call_args.args[3]
        self.assertEqual(tables['IDOC_CONTROL_REC_40'][0]['DIRECT'], '2')
        self.assertEqual(tables['IDOC_CONTROL_REC_40'][0]['TABNAM'], 'EDI_DC40')
        self.assertEqual(tables['IDOC_DATA_REC_40'][0]['SEGNAM'], 'E2EDK01005')
        with patch.object(adapter, '_jco_call') as send, self.assertRaises(SapFault) as raised:
            adapter.execute('post_idoc', {'mode': 'external', 'idocType': 'ORDERS05'}, {'control': {'MANDT': '100'}, 'data': []})
        self.assertEqual(raised.exception.fault_type, 'SAP_IDOC_RENDER')
        send.assert_not_called()


class SapReadTableTests(unittest.TestCase):
    fields = [{'FIELDNAME': 'MATNR', 'OFFSET': '000000', 'LENGTH': '000018', 'TYPE': 'C'},
              {'FIELDNAME': 'ERSDA', 'OFFSET': '000019', 'LENGTH': '000008', 'TYPE': 'D'},
              {'FIELDNAME': 'BRGEW', 'OFFSET': '000028', 'LENGTH': '000014', 'TYPE': 'P'},
              {'FIELDNAME': 'NUMTP', 'OFFSET': '000043', 'LENGTH': '000004', 'TYPE': 'N'}]

    def run_read(self, rows, **cfg):
        worker = FakeWorker(result={'ok': True, 'tables': {'FIELDS': self.fields, 'DATA': [{'WA': row} for row in rows]}})
        with patch('app.sap.start_sap_worker', return_value=worker):
            return SapAdapter().execute('read_table', {**EXTERNAL, 'tableName': 'MARA', **cfg}, {}), worker

    def test_convert_types_is_opt_in(self):
        row = 'MAT-1'.ljust(18) + '|20240115|' + '12.500'.rjust(14) + '|0042'
        result, worker = self.run_read([row, 'MAT-2'.ljust(18) + '|00000000|' + '3-'.rjust(14) + '|0001'])
        self.assertEqual((result['rows'][0]['ERSDA'], result['rows'][0]['BRGEW'].strip(), result['rows'][0]['NUMTP']),
                         ('20240115', '12.500', '0042'))
        self.assertEqual(worker.calls[-1]['functionName'], 'RFC_READ_TABLE')
        result, _ = self.run_read([row, 'MAT-2'.ljust(18) + '|00000000|' + '3-'.rjust(14) + '|0001'], convertTypes=True)
        self.assertEqual(result['rows'][0], {'MATNR': 'MAT-1', 'ERSDA': '2024-01-15', 'BRGEW': 12.5, 'NUMTP': '0042'})
        self.assertEqual(result['rows'][1], {'MATNR': 'MAT-2', 'ERSDA': None, 'BRGEW': -3, 'NUMTP': '0001'})
        # A decimal comma (SAP user decimal notation) stays text rather than being guessed.
        self.assertEqual(SapAdapter._read_table_value('1.234,50', 'P'), '1.234,50')
        self.assertEqual(SapAdapter._read_table_value('235959', 'T'), '23:59:59')

    def test_alternative_read_function_and_data_buffer_exceeded_hint(self):
        _, worker = self.run_read([], readTableFunction='BBP_RFC_READ_TABLE')
        self.assertEqual(worker.calls[-1]['functionName'], 'BBP_RFC_READ_TABLE')
        self.assertEqual(worker.calls[-1]['argument.QUERY_TABLE'], 'MARA')
        with self.assertRaises(SapConfigurationError):
            self.run_read([], readTableFunction='RFC_READ_TABLE; DROP')
        worker = FakeWorker(fail=bridge_error('DATA_BUFFER_EXCEEDED', errorType='com.sap.conn.jco.AbapException',
                                              sapErrorGroup='JCO_ERROR_ABAP_EXCEPTION', sapErrorKey='DATA_BUFFER_EXCEEDED'))
        with patch('app.sap.start_sap_worker', return_value=worker), self.assertRaises(SapFault) as raised:
            SapAdapter().execute('read_table', {**EXTERNAL, 'tableName': 'MARA'}, {})
        self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_ABAP_EXCEPTION', 'DATA_BUFFER_EXCEEDED'))
        self.assertIn('512-character', str(raised.exception))


class SapSessionAndListenerTests(unittest.TestCase):
    def test_call_after_dynamic_close_ignores_the_closed_session_in_last(self):
        adapter = SapAdapter()
        closed = adapter.execute('dynamic_connection', {'mode': 'mock', 'sessionID': 'luw-9', 'terminateConnection': True}, {})
        self.assertTrue(closed['terminated'])
        adapter.execute('invoke_rfc_bapi', {'mode': 'mock', 'functionName': 'STFC_CONNECTION'}, closed)
        with self.assertRaises(SapFault) as raised:
            adapter.execute('invoke_rfc_bapi', {'mode': 'mock', 'functionName': 'STFC_CONNECTION'}, {'sessionID': 'luw-9'})
        self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_SESSION', 'SESSION_NOT_FOUND'))

    def test_duplicate_or_excess_session_fails_before_starting_a_jvm(self):
        adapter = SapAdapter()
        adapter.sessions['s1'] = {'config': {}, 'worker': None, 'transactional': False, 'expiresAt': time.monotonic() + 60}
        with patch('app.sap.start_sap_worker') as start:
            with self.assertRaises(SapFault) as raised:
                adapter.execute('dynamic_connection', {**EXTERNAL, 'sessionID': 's1'}, {})
            self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_SESSION', 'SESSION_EXISTS'))
            with self.assertRaises(SapFault) as raised:
                adapter.execute('dynamic_connection', {**EXTERNAL, 'maximumDynamicSessions': 1}, {})
            self.assertEqual(raised.exception.code, 'SESSION_LIMIT')
            start.assert_not_called()

    def test_credentials_are_not_returned_or_reported(self):
        adapter = SapAdapter()
        worker = FakeWorker(fail=bridge_error('Name or password is incorrect', errorType='com.sap.conn.jco.JCoException',
                                              sapErrorGroup='JCO_ERROR_LOGON_FAILURE'))
        with patch('app.sap.start_sap_worker', return_value=worker):
            with self.assertRaises(SapFault) as raised:
                adapter.execute('dynamic_connection', {**EXTERNAL, 'sessionID': 'cred'}, {})
        text = json.dumps({'message': str(raised.exception), 'details': raised.exception.details}, default=str)
        self.assertEqual(raised.exception.fault_type, 'SAP_LOGON')
        self.assertNotIn(EXTERNAL['password'], text)
        opened = adapter.execute('dynamic_connection', {**EXTERNAL, 'mode': 'mock', 'sessionID': 'ok'}, {})
        self.assertNotIn(EXTERNAL['password'], json.dumps(opened))
        self.assertNotIn('password', json.dumps(opened).lower())

    def test_pool_keys_differ_per_connection_but_hold_no_plaintext_secret(self):
        adapter = SapAdapter()
        started = []
        with patch('app.sap.start_sap_worker', side_effect=lambda cfg, values: started.append(FakeWorker()) or started[-1]):
            adapter.execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'X'}, {})
            adapter.execute('invoke_rfc_bapi', {**EXTERNAL, 'functionName': 'X'}, {})
            adapter.execute('invoke_rfc_bapi', {**EXTERNAL, 'password': 'other', 'functionName': 'X'}, {})
        self.assertEqual(len(started), 2)
        self.assertEqual(len(adapter.client_pools), 2)
        self.assertFalse(any(EXTERNAL['password'] in key for key in adapter.client_pools))

    def test_rfc_reply_is_sent_once_and_only_inside_a_listener_flow(self):
        adapter = SapAdapter()
        with self.assertRaises(SapFault) as raised:
            adapter.reply_rfc({}, {'RESULT': 'OK'})
        self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_LISTENER', 'NO_LISTENER_REQUEST'))
        transport = {'deliveryId': 'd1', 'listenerKey': 'k1', 'functionName': 'Z_RFC'}
        with patch.object(adapter, 'acknowledge_idoc') as acknowledge:
            self.assertEqual(adapter.reply_rfc(transport, 'OK'), {'RESULT': 'OK'})
            acknowledge.assert_called_once_with('k1', 'd1', True, {'RESULT': 'OK'})
            with self.assertRaises(SapFault) as raised:
                adapter.reply_rfc(transport, {'RESULT': 'again'})
            self.assertEqual(raised.exception.code, 'ALREADY_REPLIED')
            self.assertEqual(acknowledge.call_count, 1)
        late = {'deliveryId': 'd2', 'listenerKey': 'k1'}
        adapter._reply_deadlines['d2'] = time.monotonic() - 1
        with patch.object(adapter, 'acknowledge_idoc') as acknowledge, self.assertRaises(SapFault) as raised:
            adapter.reply_rfc(late, {})
        self.assertEqual((raised.exception.fault_type, raised.exception.code), ('SAP_TIMEOUT', 'REPLY_TIMEOUT'))
        acknowledge.assert_not_called()
        lost = {'deliveryId': 'd3', 'listenerKey': 'gone'}
        with self.assertRaises(SapFault) as raised:
            adapter.reply_rfc(lost, {})
        self.assertEqual(raised.exception.code, 'REPLY_FAILED')

    def test_listener_reply_writes_exports_changing_and_tables(self):
        listener = object.__new__(SapJcoListener)
        listener.process = Mock(); listener.process.poll.return_value = None
        listener.process.stdin = io.StringIO()
        listener._command_lock = threading.Lock()
        listener.acknowledge('7', True, {'exports': {'RESULT': 'OK'}, 'changing': {'COUNTER': 2}, 'tables': {'ITEMS': [{'POSNR': '10'}]}})
        lines = [line.split('\t')[2] for line in listener.process.stdin.getvalue().splitlines() if line.startswith('set')]
        self.assertEqual(lines, ['export.RESULT', 'changing.COUNTER', 'table.ITEMS.0.POSNR'])
        # Without an exports wrapper, changing is not sent as an export.
        listener.process.stdin = io.StringIO()
        listener.acknowledge('8', True, {'RESULT': 'OK', 'changing': {'COUNTER': 3}})
        lines = [line.split('\t')[2] for line in listener.process.stdin.getvalue().splitlines() if line.startswith('set')]
        self.assertEqual(lines, ['export.RESULT', 'changing.COUNTER'])


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'a JDK is required for the Java bridge checks')
class SapJavaBridgeTests(unittest.TestCase):
    def test_bridge_reports_jco_group_key_bapi_return_and_table_values(self):
        root = Path(__file__).resolve().parents[2]
        fixtures = Path(__file__).resolve().parent / 'fixtures'
        with tempfile.TemporaryDirectory() as output:
            sources = [str(path) for path in (fixtures / 'sapjco').rglob('*.java')]
            sources += [str(root / 'java-bridge' / 'src' / 'com' / 'mina' / 'bridge' / 'MinaJavaBridge.java'),
                        str(fixtures / 'SapJcoBridgeHarness.java')]
            compiled = subprocess.run(['javac', '-encoding', 'UTF-8', '-nowarn', '-d', output, *sources], capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stderr[-2000:])
            run = subprocess.run(['java', '-cp', output, 'SapJcoBridgeHarness'], capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        result = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertEqual((result['abap']['sapErrorGroup'], result['abap']['sapErrorKey']), ('JCO_ERROR_ABAP_EXCEPTION', 'TABLE_NOT_AVAILABLE'))
        self.assertEqual(result['logon']['sapErrorGroup'], 'JCO_ERROR_LOGON_FAILURE')
        self.assertNotIn('sapErrorGroup', result['plain'])
        self.assertEqual((result['returnFailed'], result['returnPassed']), (True, False))
        # A table-typed field stays a list of rows; DATS uses JCo's text; BigDecimal is plain.
        self.assertEqual(result['structure'], {'VBELN': '4711', 'AMOUNT': 1000, 'ITEMS': [
            {'POSNR': '000010', 'EDATU': '2024-01-15'}, {'POSNR': '000020', 'EDATU': '2024-01-15'}]})
        # Nested tables, single-value tables and table-typed import parameters are written in row order.
        self.assertEqual(result['imports'], {'HEADER': {'ITEMS': [{'MATNR': 'A', 'TEXTS': [{}, {'T': 'second'}]}, {'MATNR': 'B'}]},
                                             'IT_IDS': [{'line': '7'}, {'line': '8'}], 'IT_ROWS': [{'A': '1'}]})
        self.assertEqual([row['TEXT'] for row in result['tables']['OPTIONS']], [f'row{index}' for index in range(12)])
        self.assertIn('MISSING', result['missing'])
        # The Python mapping understands what the bridge reports.
        error = JavaBridgeError(result['abap']['message']); error.response = result['abap']
        fault = sap_fault_from_bridge(error)
        self.assertEqual((fault.fault_type, fault.code), ('SAP_ABAP_EXCEPTION', 'TABLE_NOT_AVAILABLE'))


if __name__ == '__main__':
    unittest.main()
