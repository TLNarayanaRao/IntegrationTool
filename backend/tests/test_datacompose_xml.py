"""DataCompose audit: XML mapping parity (visual rules vs generated XSLT) and
safety of user values and XML input."""
import tempfile
import unittest
from pathlib import Path

from lxml import etree

from app.data_formats import DataFormats
from app.mapper import execute
from app.mapper_xml import parse_xml, transform_xml, xpath_value

TARGET = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:out" xmlns="urn:out" elementFormDefault="qualified">
<xs:element name="Invoice"><xs:complexType><xs:sequence>
  <xs:element name="Number" type="xs:string"/>
  <xs:element name="Note" type="xs:string" minOccurs="0"/>
  <xs:element name="Total" type="xs:decimal"/>
  <xs:element name="Line" minOccurs="0" maxOccurs="unbounded"><xs:complexType><xs:sequence>
     <xs:element name="Sku" type="xs:string"/><xs:element name="Qty" type="xs:integer"/>
  </xs:sequence></xs:complexType></xs:element>
</xs:sequence></xs:complexType></xs:element></xs:schema>'''
SOURCE = '''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
<xs:element name="Order"><xs:complexType><xs:sequence>
  <xs:element name="Id" type="xs:string"/><xs:element name="Amount" type="xs:decimal"/>
  <xs:element name="Item" minOccurs="0" maxOccurs="unbounded"><xs:complexType><xs:sequence>
     <xs:element name="Code" type="xs:string"/><xs:element name="Count" type="xs:integer"/>
  </xs:sequence></xs:complexType></xs:element>
</xs:sequence></xs:complexType></xs:element></xs:schema>'''
INJECTION = "x'); document('file:///etc/passwd') (' ]]> <evil/> {$x}"
RULES = [
    {'target': 'Invoice.Number', 'source': '${Order.Id}'},
    {'target': 'Invoice.Note', 'constant': INJECTION},
    {'target': 'Invoice.Total', 'source': '${Order.Amount}'},
    {'target': 'Invoice.Line', 'operator': 'for-each', 'source': '${Order.Item}'},
    {'target': 'Invoice.Line.Sku', 'source': '${Order.Item.Code}'},
    {'target': 'Invoice.Line.Qty', 'source': '${Order.Item.Count}'},
]
DOCUMENTS = [
    '<Order><Id>A&amp;1 \'q" &lt;x&gt; Zoë</Id><Amount>12345678901234567.89</Amount>'
    '<Item><Code>X</Code><Count>2</Count></Item><Item><Code>Y</Code><Count>3</Count></Item></Order>',
    '<Order><Id>B</Id><Amount>1.10</Amount><Item><Code>Z</Code><Count>1</Count></Item></Order>',  # single occurrence
    '<Order><Id>C</Id><Amount>0</Amount></Order>',  # no occurrence
]


def infoset(xml):
    """Namespace-aware element tree, independent of the prefixes chosen when serializing."""
    def walk(node):
        return (node.tag, (node.text or '').strip(), sorted(node.attrib.items()), [walk(child) for child in node])
    return walk(etree.fromstring(xml.encode()))


class XmlMappingParityTests(unittest.TestCase):
    def test_visual_rules_and_generated_xslt_produce_the_same_document(self):
        formats = DataFormats()
        for xml in DOCUMENTS:
            with self.subTest(xml=xml[:40]):
                parsed = formats.parse_xml_activity({'xmlString': xml, 'schemaText': SOURCE, 'validateOutput': True,
                                                     'nilAsNull': True}, {'last': xml})
                native = execute({**parsed, 'input': parsed, 'last': parsed}, RULES,
                                 {'targetSchemaText': TARGET, 'nativeXmlOutput': True})['xmlString']
                generated = execute({'input': {'xml': xml}, 'last': {'xml': xml}}, RULES,
                                    {'targetSchemaText': TARGET, 'generatedXmlBinding': True, 'sourceSchemaText': SOURCE,
                                     'xmlSource': '${input.xml}'})['xmlString']
                self.assertEqual(infoset(native), infoset(generated))
                # Values are data: the constant is text, decimals keep every digit.
                note = etree.fromstring(native.encode()).find('{urn:out}Note')
                self.assertEqual(note.text, INJECTION)
                self.assertEqual(len(note), 0)
                total = etree.fromstring(native.encode()).find('{urn:out}Total').text
                self.assertEqual(total, etree.fromstring(xml.encode()).find('Amount').text)


class XmlSafetyTests(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False)
        handle.write('TOPSECRET'); handle.close()
        self.secret = Path(handle.name)
        self.uri = self.secret.as_uri()

    def tearDown(self):
        self.secret.unlink()

    def test_dtd_entities_and_xinclude_never_read_files(self):
        documents = [f'<!DOCTYPE r [<!ENTITY x SYSTEM "{self.uri}">]><r>&x;</r>',
                     '<!DOCTYPE r [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
                     '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;"><!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">]><r>&d;&d;&d;</r>',
                     f'<r xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include href="{self.uri}" parse="text"/></r>']
        readers = [parse_xml, lambda xml: DataFormats().parse_xml_activity({'xmlString': xml}, {'last': xml}),
                   lambda xml: execute({'input': {'x': xml}}, [{'target': 'v', 'source': 'xpath("string(/r)", ${input.x})'}])]
        for xml in documents:
            for reader in readers:
                with self.subTest(xml=xml[:30], reader=reader):
                    try:
                        result = reader(xml)
                    except Exception:
                        continue  # rejected
                    text = etree.tostring(result, encoding='unicode') if hasattr(result, 'tag') else str(result)
                    self.assertNotIn('TOPSECRET', text)

    def test_xpath_and_stylesheets_cannot_read_local_files(self):
        root = parse_xml('<r/>')
        for version in ('1.0', '2.0'):
            for expression in (f"unparsed-text('{self.uri}')", f"doc('{self.uri}')", f"document('{self.uri}')"):
                with self.subTest(version=version, expression=expression[:16]), self.assertRaises(Exception):
                    xpath_value(root, expression, version, {})
        style = ('<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform"><xsl:template match="/">'
                 f'<out><xsl:value-of select="document(\'{self.uri}\')"/></out></xsl:template></xsl:stylesheet>')
        try:
            result = transform_xml(root, style)
        except Exception:
            return
        self.assertNotIn('TOPSECRET', etree.tostring(result, encoding='unicode'))


if __name__ == '__main__':
    unittest.main()
