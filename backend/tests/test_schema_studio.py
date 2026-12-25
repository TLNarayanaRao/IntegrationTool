import json
import unittest

from app.schema_studio import check_schema

XSD = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:o="urn:o" targetNamespace="urn:o" elementFormDefault="qualified">
  <xs:element name="order">
    <xs:complexType>
      <xs:sequence>
        <xs:element name="id" type="xs:integer"/>
      </xs:sequence>
    </xs:complexType>
  </xs:element>
</xs:schema>'''
SCHEMA = {'$schema': 'https://json-schema.org/draft/2020-12/schema', 'type': 'object', 'required': ['id'], 'properties': {'id': {'type': 'integer'}}}


class SchemaStudioCheckTests(unittest.TestCase):
    def test_xsd_and_its_documents(self):
        self.assertEqual(check_schema(XSD), {'valid': True, 'problems': [], 'documentValid': None, 'documentProblems': []})
        self.assertTrue(check_schema(XSD, instance='<order xmlns="urn:o"><id>1</id></order>')['documentValid'])
        result = check_schema(XSD, instance='<order xmlns="urn:o">\n<id>x</id></order>')
        self.assertFalse(result['documentValid'])
        self.assertEqual(result['documentProblems'][0]['line'], 2)
        self.assertNotIn('{urn:o}', result['documentProblems'][0]['message'])
        self.assertEqual(check_schema(XSD, instance='<order')['documentValid'], False)

    def test_xsd_problems_have_lines(self):
        result = check_schema(XSD.replace('xs:integer', 'xs:integr'))
        self.assertFalse(result['valid'])
        self.assertEqual(result['problems'][0]['line'], 5)
        self.assertIn('xs:integr', result['problems'][0]['message'])
        self.assertTrue(check_schema(XSD.replace('</xs:sequence>', ''))['problems'])
        self.assertTrue(check_schema('<!DOCTYPE a [<!ENTITY x SYSTEM "file:///c:/windows/win.ini">]>' + XSD)['problems'])

    def test_every_declaration_is_checked_not_only_the_default_structure(self):
        text = XSD.replace('<xs:schema ', '<xs:schema xmlns:m="urn:mina:schema-selection" m:structure="element|{urn:o}order" m:element="{urn:o}order" ')
        broken = text.replace('</xs:schema>', '<xs:element name="other" type="o:Gone"/></xs:schema>')
        self.assertTrue(check_schema(text)['valid'])
        self.assertFalse(check_schema(broken)['valid'])

    def test_included_project_files_are_used_and_nothing_else(self):
        text = XSD.replace('<xs:element name="order">', '<xs:include schemaLocation="types/common.xsd"/><xs:element name="extra" type="o:Code"/><xs:element name="order">')
        common = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:o"><xs:simpleType name="Code"><xs:restriction base="xs:string"/></xs:simpleType></xs:schema>'
        self.assertTrue(check_schema(text, 'orders/order.xsd', [('orders/types/common.xsd', common)])['valid'])
        self.assertTrue(check_schema(text, 'orders/order.xsd')['problems'])
        self.assertTrue(check_schema(text.replace('types/common.xsd', 'file:///c:/x.xsd'), 'orders/order.xsd')['problems'])

    def test_json_schema_and_its_documents(self):
        text = json.dumps(SCHEMA)
        self.assertTrue(check_schema(text, instance='{"id": 1}')['documentValid'])
        result = check_schema(text, instance='{"id": "1"}')
        self.assertFalse(result['documentValid'])
        self.assertIn('id', result['documentProblems'][0]['message'])
        self.assertEqual(check_schema(text, instance='{\n"id": }')['documentProblems'][0]['line'], 2)
        self.assertIn('properties/id/type', check_schema(json.dumps({**SCHEMA, 'properties': {'id': {'type': 'whole'}}}))['problems'][0]['message'])
        self.assertEqual(check_schema('{"type":')['problems'][0]['line'], 1)
        self.assertTrue(check_schema('[]')['problems'])

    def test_json_references_use_project_files(self):
        text = json.dumps({**SCHEMA, 'properties': {'id': {'$ref': 'code.schema.json'}}})
        documents = [('a/code.schema.json', '{"type": "string"}')]
        self.assertTrue(check_schema(text, 'a/order.schema.json', documents, '{"id": "x"}')['documentValid'])
        self.assertFalse(check_schema(text, 'a/order.schema.json', documents, '{"id": 1}')['documentValid'])
        self.assertTrue(check_schema(text, 'a/order.schema.json', (), '{"id": 1}')['documentProblems'])

    def test_size_is_limited(self):
        with self.assertRaises(ValueError):
            check_schema('{' + ' ' * (8 * 1024 ** 2) + '}')

    def test_route(self):
        from fastapi.testclient import TestClient
        from app.main import app
        client = TestClient(app)
        response = client.post('/api/schemas/check', json={'content': XSD, 'name': 'order.xsd', 'instance': '<a/>'})
        if response.status_code in (401, 403):
            self.skipTest('sign-in is on in this environment')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['documentValid'])


if __name__ == '__main__':
    unittest.main()
