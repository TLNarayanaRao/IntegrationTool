import json
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from app.main import mapper_test

class MapperPreviewTests(unittest.TestCase):
    def test_text_json_schema_preserves_wrapped_root_array(self):
        result = mapper_test({'inputJson':'[{"id":"A"},{"id":"B"}]',
            'options':{'sourceSchema':'{"type":"object","properties":{"value":{"type":"array"}}}',
                       'sampleSource':{'format':'json'}},
            'mappings':[{'target':'ids','source':'${last.value.id}'}]})
        self.assertEqual(result['output'], {'ids':['A','B']})

    def test_compact_utf8_limit_and_nonfinite_number_handling(self):
        from app.mapper import execute
        options = {'maxOutputSizeKb':1}
        for value in ('"'*510, 'é'*510, '\x01'*170):
            with self.assertRaisesRegex(ValueError,'exceeds 1 KB'):
                execute({}, [{'target':'v','constant':value}], options)
        exact = 'é'*508
        self.assertEqual(execute({}, [{'target':'v','constant':exact}], options), {'v':exact})
        for expr in ('number("Infinity")','jsonParse("[1e999]")','decimal("NaN")'):
            with self.assertRaisesRegex(ValueError,'non-finite'):
                execute({}, [{'target':'v','source':expr}])
            self.assertEqual(execute({}, [{'target':'v','source':expr}], {'onMappingError':'use-null'}), {'v':None})

    def test_json_output_is_generated_without_changing_runtime_value(self):
        result = mapper_test({'input':{'name':'Ada'},'mappings':[{'source':'${input.name}','target':'person.name'}]})
        self.assertEqual(result['output'], {'person':{'name':'Ada'}})
        self.assertEqual(json.loads(result['outputText']), result['output'])
        self.assertEqual(result['outputFormat'], 'json')

    def test_json_input_text_preserves_large_integer_ids(self):
        result = mapper_test({
            'inputJson': '{"id":9007199254740993}',
            'mappings': [{'source': '${input.id}', 'target': 'id'}],
        })
        self.assertEqual(result['output'], {'id': 9007199254740993})
        self.assertEqual(json.loads(result['outputText']), result['output'])

    def test_preview_preserves_nested_paths_and_whole_upstream_values(self):
        sample = {'customer': {'name': 'Ada'}, 'name': 'Grace', 'Alias': {'name': None}, 'empty': {}}
        mappings = [
            {'target': 'nested', 'source': '${customer.name}'},
            {'target': 'named', 'source': 'upperCase(${Read-File.customer.name})'},
            {'target': 'wrapped', 'source': 'jsonPointer(${activities.parse.output}, "/customer/name")'},
            {'target': 'null', 'source': '${Alias.name}', 'nullPolicy': 'keep'},
            {'target': 'missing', 'source': '${empty.name}'},
            {'target': 'branch', 'operator': 'if', 'condition': '${input.customer.name} = "Ada"', 'constant': True},
        ]
        preview = mapper_test({'input': sample, 'mappings': mappings})
        expected = {'nested': 'Ada', 'named': 'ADA', 'wrapped': 'Ada', 'null': None, 'branch': True}
        self.assertEqual(preview['output'], expected)
        from app.transformation import run_cases
        suite = run_cases({'mappings': mappings}, [{'input': sample, 'expected': expected}])
        self.assertTrue(suite['passed'], suite)

    def test_named_xsd_target_has_xml_preview_and_repeated_elements(self):
        schema = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:orders" elementFormDefault="qualified"><xs:complexType name="OrderType"><xs:sequence><xs:element name="name" type="xs:string" maxOccurs="unbounded"/></xs:sequence></xs:complexType><xs:element name="Order" type="OrderType"/></xs:schema>'
        result = mapper_test({'input':{},'mappings':[{'target':'Order.name','constant':['Ada','Grace']}], 'targetSchema':schema,'options':{'validateOutput':False}})
        self.assertEqual(result['output'], {'Order':{'name':['Ada','Grace']}})
        root = ET.fromstring(result['outputText'])
        self.assertEqual(root.tag, '{urn:orders}Order')
        self.assertEqual([child.text for child in root], ['Ada','Grace'])
        self.assertEqual(result['outputFormat'], 'xml')

    def test_xml_function_output_is_displayed_without_json_quotes(self):
        with patch('app.main.execute_mapping', return_value='<person><name>Ada</name></person>'):
            result = mapper_test({'input':{'name':'Ada'},'mappings':[]})
        self.assertEqual(result['outputText'], result['output'])
        self.assertEqual(result['outputFormat'], 'xml')

    def test_visual_mapping_xml_preview_resolves_project_includes(self):
        schema = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:include schemaLocation="types/detail.xsd"/>
          <xs:element name="Order" type="Detail"/>
        </xs:schema>'''
        included = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
          <xs:complexType name="Detail"><xs:sequence>
            <xs:element name="line" type="xs:string" maxOccurs="unbounded"/>
          </xs:sequence></xs:complexType>
        </xs:schema>'''
        result = mapper_test({
            'input': {'lines': ['first', 'second']},
            'mappings': [{'source': '${input.lines}', 'target': 'Order.line'}],
            'targetSchema': schema,
            'options': {
                'xmlTargetSchemaPath': 'orders/order.xsd',
                'xmlSchemaDocuments': {'orders/types/detail.xsd': included},
            },
        })
        self.assertTrue(result['valid'])
        self.assertEqual(result['output'], {'Order': {'line': ['first', 'second']}})
        self.assertEqual([line.text for line in ET.fromstring(result['outputText'])], ['first', 'second'])
        from app.transformation import read_template, run_cases, template
        config = {'targetSchemaText': schema, 'mappings': [{'source': '${input.lines}', 'target': 'Order.line'}],
                  'xmlTargetSchemaPath': 'orders/order.xsd',
                  'xmlSchemaDocuments': {'orders/types/detail.xsd': included}}
        reopened = read_template(template(config, 'Order-mapping', '1.0.0'))
        suite = run_cases(reopened, [{'input': {'lines': ['first', 'second']}, 'expected': result['output']}])
        self.assertTrue(suite['passed'], suite)
