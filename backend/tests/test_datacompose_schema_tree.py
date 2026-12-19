"""DataCompose audit: schema trees used for matching, impact analysis and coverage."""
import unittest

from app.mapper import flatten_schema, validate_output

XS = 'xmlns:xs="http://www.w3.org/2001/XMLSchema"'


def fields(schema):
    return {row['path']: row for row in flatten_schema(schema)}


class XsdTreeTests(unittest.TestCase):
    def test_choice_arms_are_not_each_required(self):
        schema = f'''<xs:schema {XS}><xs:element name="Pay"><xs:complexType><xs:sequence>
          <xs:choice><xs:element name="Card" type="xs:string"/>
            <xs:element name="Bank"><xs:complexType><xs:sequence><xs:element name="Iban" type="xs:string"/>
            </xs:sequence></xs:complexType></xs:element></xs:choice>
          <xs:element name="Amount" type="xs:decimal" nillable="true"/>
          <xs:sequence minOccurs="0"><xs:element name="Memo" type="xs:string"/></xs:sequence>
          <xs:element name="Cur" type="xs:string" minOccurs="0"/>
        </xs:sequence></xs:complexType></xs:element></xs:schema>'''
        tree = fields(schema)
        self.assertEqual({path: row['required'] for path, row in tree.items()},
                         {'Pay.Card': False, 'Pay.Bank.Iban': False, 'Pay.Amount': True, 'Pay.Memo': False, 'Pay.Cur': False})
        self.assertTrue(tree['Pay.Amount']['nillable'])
        # Validation still enforces exactly one arm.
        self.assertEqual(validate_output({'Pay': {'Card': 'x', 'Amount': 1}}, schema), [])
        self.assertTrue(validate_output({'Pay': {'Amount': 1}}, schema))

    def test_repeating_compositors_mark_their_members_repeating(self):
        schema = f'''<xs:schema {XS}><xs:element name="Batch"><xs:complexType><xs:sequence maxOccurs="unbounded">
          <xs:element name="Key" type="xs:string"/><xs:element name="Value" type="xs:int"/>
        </xs:sequence></xs:complexType></xs:element></xs:schema>'''
        tree = fields(schema)
        self.assertTrue(tree['Batch.Key']['repeating'])
        self.assertEqual(tree['Batch.Value']['type'], 'integer')

    def test_recursive_types_terminate(self):
        schema = f'''<xs:schema {XS}><xs:element name="Tree" type="NodeT"/>
          <xs:complexType name="NodeT"><xs:sequence><xs:element name="Name" type="xs:string"/>
          <xs:element name="Child" type="NodeT" minOccurs="0" maxOccurs="unbounded"/></xs:sequence></xs:complexType></xs:schema>'''
        self.assertEqual(list(fields(schema)), ['Tree.Name', 'Tree.Child'])

    def test_recursive_json_schema_terminates(self):
        schema = {'type': 'object', 'properties': {'node': {'$ref': '#/$defs/Node'}},
                  '$defs': {'Node': {'type': 'object', 'required': ['name'], 'properties': {
                      'name': {'type': 'string'}, 'children': {'type': 'array', 'items': {'$ref': '#/$defs/Node'}}}}}}
        tree = fields(schema)
        self.assertEqual(list(tree), ['node.name', 'node.children'])
        self.assertTrue(tree['node.name']['required'])


if __name__ == '__main__':
    unittest.main()
