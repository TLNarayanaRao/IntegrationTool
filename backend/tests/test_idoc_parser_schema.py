"""IDoc Parser without an SAP connection: XSD from Schemas, IDoc from the IDoc Listener."""
import asyncio
import json
import unittest
from unittest.mock import patch

from app.models import Activity, Project, SharedResource
from app.runtime import WorkflowRuntime
from app.sap import SapAdapter

# The layout SAP exports from transaction WE60: nested segments with a SEGMENT attribute.
field = lambda name, width: (f'<xsd:element name="{name}" minOccurs="0"><xsd:simpleType><xsd:restriction base="xsd:string">'
                             f'<xsd:maxLength value="{width}"/></xsd:restriction></xsd:simpleType></xsd:element>')
SEGMENT = '<xsd:attribute name="SEGMENT" fixed="1" use="required"/>'
XSD = f'''<?xml version="1.0" encoding="UTF-8"?>
<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" version="1.0">
 <xsd:element name="ORDERS05"><xsd:complexType><xsd:sequence>
  <xsd:element name="IDOC"><xsd:complexType><xsd:sequence>
   <xsd:element name="EDI_DC40" type="EDI_DC40.ORDERS.ORDERS05"/>
   <xsd:element name="E1EDK01" minOccurs="0"><xsd:complexType><xsd:sequence>{field('ACTION', 3)}{field('BELNR', 10)}</xsd:sequence>{SEGMENT}</xsd:complexType></xsd:element>
   <xsd:element name="E1EDP01" minOccurs="0" maxOccurs="999999"><xsd:complexType><xsd:sequence>{field('POSEX', 6)}{field('MENGE', 15)}
     <xsd:element name="E1EDP19" minOccurs="0" maxOccurs="5"><xsd:complexType><xsd:sequence>{field('QUALF', 3)}{field('IDTNR', 35)}</xsd:sequence>{SEGMENT}</xsd:complexType></xsd:element>
   </xsd:sequence>{SEGMENT}</xsd:complexType></xsd:element>
  </xsd:sequence><xsd:attribute name="BEGIN" type="xsd:string" fixed="1" use="required"/></xsd:complexType></xsd:element>
 </xsd:sequence></xsd:complexType></xsd:element>
 <xsd:complexType name="EDI_DC40.ORDERS.ORDERS05"><xsd:sequence>{field('TABNAM', 10)}{field('DOCNUM', 16)}{field('IDOCTYP', 30)}</xsd:sequence>{SEGMENT}</xsd:complexType>
</xsd:schema>'''
XML = ('<ORDERS05><IDOC BEGIN="1"><EDI_DC40 SEGMENT="1"><DOCNUM>42</DOCNUM><IDOCTYP>ORDERS05</IDOCTYP></EDI_DC40>'
       '<E1EDK01 SEGMENT="1"><BELNR>4500</BELNR></E1EDK01>'
       '<E1EDP01 SEGMENT="1"><POSEX>10</POSEX><E1EDP19 SEGMENT="1"><IDTNR>BOLT</IDTNR></E1EDP19></E1EDP01></IDOC></ORDERS05>')
DEFINITION = {'idocType': 'ORDERS05', 'schema': XSD}


def flat():
    rows = ['EDI_DC40'.ljust(10) + '100' + '42'.zfill(16) + '750'.ljust(4) + '3021'.ljust(6) + 'ORDERS05'.ljust(30)]
    for number, (name, parent, data) in enumerate((('E2EDK01005', 0, '   4500'), ('E2EDP01007', 0, '000010' + '3.000'), ('E2EDP19002', 2, '001BOLT')), 1):
        rows.append(name.ljust(30) + '100' + '42'.zfill(16) + f'{number:06d}{parent:06d}02' + data.ljust(1000))
    return '\n'.join(rows)


def project(parser, *, middle=(), connection=None, schemas=()):
    listener = {'operation': 'idoc_listener', 'resourceId': 's'}
    steps = [{'id': 'listen', 'type': 'sap', 'name': 'IDoc Listener', 'config': listener}, *middle,
             {'id': 'parse', 'type': 'sap', 'name': 'IDoc Parser', 'config': {'operation': 'idoc_parser', 'idocOutputMode': 'JSON', **parser}}]
    links = [{'id': f't{i}', 'source': a['id'], 'target': b['id'], 'type': 'success'} for i, (a, b) in enumerate(zip(steps, steps[1:]))]
    return Project.model_validate({'id': 'p', 'name': 'IDoc', 'schemas': list(schemas),
                                   'resources': [] if connection is None else [{'id': 's', 'type': 'sap', 'name': 'SAP', 'config': connection}],
                                   'tasks': [{'id': 'main', 'name': 'Main', 'kind': 'starter', 'groups': [], 'activities': steps, 'transitions': links}]})


def run(item):
    async def execute():
        runtime = WorkflowRuntime()
        return await runtime.run(item.tasks[0], {}, {resource.id: resource for resource in item.resources}, {}, project=item,
                                 entry_activity_id='listen', event_output={'payload': XML, 'IDocXML': XML, 'received': True})
    return asyncio.run(execute())


ASSET = {'id': 'orders', 'name': 'ORDERS05.xsd', 'type': 'xsd', 'content': XSD}


class IdocParserSchemaTests(unittest.TestCase):
    def assertParsed(self, result):
        self.assertEqual(result.status, 'completed', [entry['message'] for entry in result.logs if entry.get('level') == 'ERROR'])
        document = result.output['SAPIDoc']['ORDERS05']['IDOC']
        self.assertEqual(document['E1EDK01']['BELNR'], '4500')
        self.assertEqual(document['E1EDP01'][0]['E1EDP19'][0]['IDTNR'], 'BOLT')  # single segments stay arrays, as the XSD says

    def test_an_xsd_from_schemas_replaces_the_connection(self):
        self.assertParsed(run(project({'schemaId': 'orders'}, schemas=[ASSET])))
        self.assertParsed(run(project({'schemaText': XSD})))

    def test_without_an_xsd_the_listener_supplies_the_definition(self):
        self.assertParsed(run(project({}, connection={'selectedIdoc': DEFINITION})))
        self.assertParsed(run(project({'resourceId': 'deleted'}, connection={'selectedIdoc': DEFINITION})))

    def test_an_unmapped_parser_reads_the_listener_past_other_activities(self):
        log = {'id': 'log', 'type': 'log', 'name': 'Log', 'config': {'message': 'received', 'level': 'INFO'}}
        for unmapped in ({}, {'payload': '${last}'}, {'IDoc': ''}, {'inputMappings': {'IDoc': '${last}'}}):
            with self.subTest(unmapped):
                self.assertParsed(run(project({'schemaId': 'orders', **unmapped}, middle=[log], schemas=[ASSET])))

    def test_a_whole_idoc_mapped_to_sapidoc_is_parsed_and_nothing_is_a_fault(self):
        text = '<ORDERS05><IDOC><EDI_DC40><DOCNUM>17</DOCNUM></EDI_DC40></IDOC></ORDERS05>'
        for operation in ('idoc_parser', 'idoc_converter'):
            for whole in (text, {'payload': text}, {'ORDERS05': {'IDOC': {'EDI_DC40': {'DOCNUM': '17'}}}}):
                for previous in ({}, {'orderId': 1}, None):
                    with self.subTest(operation=operation, whole=whole, previous=previous):
                        result = SapAdapter().execute(operation, {'SAPIDoc': whole}, previous)
                        self.assertEqual(result['SAPIDoc']['ORDERS05']['IDOC']['EDI_DC40']['DOCNUM'], '17')
            for nothing in ({}, None):
                with self.assertRaisesRegex(RuntimeError, 'received no IDoc'):
                    SapAdapter().execute(operation, {}, nothing)

    def test_a_mapped_input_is_never_replaced_by_the_listener(self):
        result = run(project({'schemaId': 'orders', 'IDoc': '${activities.listen.output.missing}'}, schemas=[ASSET]))
        self.assertEqual(result.status, 'failed')

    def test_flat_records_use_the_field_lengths_of_the_xsd(self):
        result = SapAdapter().execute('idoc_parser', {'idocType': 'ORDERS05', 'selectedIdoc': DEFINITION}, flat())
        document = result['SAPIDoc']['ORDERS05']['IDOC']
        self.assertEqual(document['E1EDK01']['BELNR'], '4500')
        self.assertEqual((document['E1EDP01'][0]['POSEX'], document['E1EDP01'][0]['MENGE']), ('000010', '3.000'))
        self.assertEqual(document['E1EDP01'][0]['E1EDP19'][0]['IDTNR'], 'BOLT')
        json.dumps(document)

    def test_another_idoc_type_and_a_missing_or_wrong_schema_are_clear_errors(self):
        def message(item):
            result = run(item)
            self.assertEqual(result.status, 'failed')
            return ' '.join(entry['message'] for entry in result.logs if entry.get('level') == 'ERROR')
        other = {**ASSET, 'content': XSD.replace('ORDERS05', 'DESADV01')}
        self.assertIn('parser expects DESADV01, received ORDERS05', message(project({'schemaId': 'orders'}, schemas=[other])))
        self.assertIn('was not found in Schemas', message(project({'schemaId': 'gone'}, schemas=[ASSET])))
        self.assertIn('not a well-formed XSD', message(project({'schemaText': '<xsd:schema'})))

    def test_only_the_sap_idoc_library_needs_a_connection(self):
        result = run(project({'schemaId': 'orders', 'parserEngine': 'SAP JIDocLib (when installed)'}, schemas=[ASSET]))
        self.assertIn('requires an SAP ECC shared connection', ' '.join(entry['message'] for entry in result.logs))

    def test_the_xsd_is_prepared_once(self):
        SapAdapter._schema_metadata.cache_clear()
        with patch.object(SapAdapter, '_nested_schema_metadata', wraps=SapAdapter._nested_schema_metadata) as prepare:
            for _ in range(4): SapAdapter().execute('idoc_parser', {'idocType': 'ORDERS05', 'selectedIdoc': DEFINITION}, flat())
        self.assertEqual(prepare.call_count, 1)


if __name__ == '__main__':
    unittest.main()
