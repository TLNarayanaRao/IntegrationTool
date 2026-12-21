"""R13 parse audit: offline SAP IDoc parser/renderer regressions."""
import time
import unittest

from app.sap import SapAdapter, SapFault
from test_sap_deep_audit import ORDERS05, control_record, data_record, orders05_flat

CFG = {'idocType': 'ORDERS05', 'selectedIdoc': ORDERS05}


class IdocParserRegressions(unittest.TestCase):
    def setUp(self):
        self.adapter = SapAdapter()

    def assertFault(self, operation, payload, fault_type, code):
        with self.assertRaises(SapFault) as caught:
            self.adapter.execute(operation, CFG, payload)
        self.assertEqual((caught.exception.fault_type, caught.exception.code), (fault_type, code))

    def test_utf8_byte_order_mark_does_not_shift_flat_records(self):
        expected = self.adapter.execute('idoc_parser', CFG, orders05_flat())['SAPIDoc']
        self.assertEqual(self.adapter.execute('idoc_parser', CFG, '\ufeff' + orders05_flat())['SAPIDoc'], expected)
        self.assertEqual(self.adapter.execute('idoc_parser', CFG, ('\ufeff' + orders05_flat()).encode('utf-8'))['SAPIDoc'],
                         expected)

    def test_xml_byte_order_mark_is_accepted(self):
        xml = self.adapter.execute('idoc_parser', {**CFG, 'idocOutputMode': 'XML'}, orders05_flat())['IDocXML']
        result = self.adapter.execute('idoc_parser', CFG, ('\ufeff' + xml).encode('utf-8'))
        self.assertEqual(result['SAPIDoc'], self.adapter.execute('idoc_parser', CFG, xml)['SAPIDoc'])

    def test_dtd_and_entities_are_rejected_not_expanded(self):
        entity = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "INJECTED">]><ORDERS05><IDOC><EDI_DC40>'
                  '<IDOCTYP>ORDERS05</IDOCTYP><X>&a;</X></EDI_DC40></IDOC></ORDERS05>')
        self.assertFault('idoc_parser', entity, 'SAP_IDOC_PARSE', 'XML_DTD_NOT_ALLOWED')
        self.assertFault('idoc_renderer', entity, 'SAP_IDOC_RENDER', 'XML_DTD_NOT_ALLOWED')

    def test_missing_and_malformed_input_are_typed_faults(self):
        self.assertFault('idoc_parser', None, 'SAP_IDOC_PARSE', 'MISSING_IDOC')
        # Malformed XML used to pass through the renderer as a "raw" IDoc.
        self.assertFault('idoc_renderer', '<ORDERS05><IDOC>', 'SAP_IDOC_RENDER', 'MALFORMED_XML')
        # Flat text that is not XML or JSON still passes through unchanged.
        self.assertEqual(self.adapter.execute('idoc_renderer', CFG, 'EDI_DC40 raw')['rawIDoc']['rawIDoc'], 'EDI_DC40 raw')

    def test_large_flat_idoc_round_trip(self):
        flat = '\n'.join([control_record()] + [data_record('E2EDP01007', index + 2, 0, '02',
                                                            str(index).zfill(6) + '12.000'.ljust(15)) for index in range(10000)])
        started = time.perf_counter()
        xml = self.adapter.execute('idoc_parser', {**CFG, 'idocOutputMode': 'XML'}, flat)['IDocXML']
        rendered = self.adapter.execute('idoc_renderer', CFG, xml)['rawIDoc']
        self.assertEqual(len(rendered['data']), 10000)
        self.assertLess(time.perf_counter() - started, 10.0)


if __name__ == '__main__':
    unittest.main()
