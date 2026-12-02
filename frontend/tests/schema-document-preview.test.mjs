import test from 'node:test';
import assert from 'node:assert/strict';
import { DOMParser as XmlParser, XMLSerializer } from '@xmldom/xmldom';
import { parseSchemaDocumentXml, schemaDocumentPreview, schemaPreviewParts } from '../src/schemaDocumentPreview.ts';

Object.assign(globalThis, {
  DOMParser: class extends XmlParser {
    constructor() {
      super({ errorHandler: (_, message) => { throw new Error(message); } });
    }
  },
  XMLSerializer,
});

test('JSON preview indents arrays and objects without changing values or their spelling', () => {
  const source = String.raw`{"numeric":90071992547409931234,"numeric":1.20e+7,"values":[{}, [], "a\"b", null]}`;
  const expected = String.raw`{
  "numeric": 90071992547409931234,
  "numeric": 1.20e+7,
  "values": [
    {},
    [],
    "a\"b",
    null
  ]
}`;
  assert.deepEqual(schemaDocumentPreview(source, false), { text: expected });
  assert.deepEqual(schemaDocumentPreview('false', false), { text: 'false' });
});

test('XML preview indents elements and preserves mixed content, inline spacing and xml:space', () => {
  const source = '<?xml version="1.0"?><m:root xmlns:m="urn:mina"><!--note--><m:item id="1"/>' +
    '<p>before <b>bold</b> after</p><p><b>one</b> <b>two</b></p>' +
    '<preserved xml:space="preserve"> <a/> </preserved><data><![CDATA[<!DOCTYPE text>]]></data></m:root>';
  assert.deepEqual(schemaDocumentPreview(source, true), { text: [
    '<?xml version="1.0"?>',
    '<m:root xmlns:m="urn:mina">',
    '  <!--note-->',
    '  <m:item id="1"/>',
    '  <p>before <b>bold</b> after</p>',
    '  <p><b>one</b> <b>two</b></p>',
    '  <preserved xml:space="preserve"> <a/> </preserved>',
    '  <data><![CDATA[<!DOCTYPE text>]]></data>',
    '</m:root>',
  ].join('\n') });
  assert.doesNotThrow(() => parseSchemaDocumentXml('<parsererror/>'));
  for (const namespace of ['http://www.mozilla.org/newlayout/xml/parsererror.xml', 'http://www.w3.org/1999/xhtml']) {
    assert.throws(() => parseSchemaDocumentXml(`<root><parsererror xmlns="${namespace}"/></root>`), /well-formed XML/);
  }
});

test('invalid, oversized and deeply nested files remain available as original text', () => {
  for (const [source, xml] of [
    ['{broken}', false],
    ['<root></other>', true],
    ['<!DOCTYPE root [<!ENTITY sample "value">]><root>&sample;</root>', true],
    [' '.repeat(2), false],
    ['[0' + ',0'.repeat(150000) + ']', false],
    ['['.repeat(150) + '0' + ']'.repeat(150), false],
  ]) {
    const preview = schemaDocumentPreview(source, xml);
    assert.equal(preview.text, source);
    assert.ok(preview.notice);
  }
});

const expandedTokens = parts => parts.flatMap(part => 'children' in part
  ? [...part.start, ...expandedTokens(part.children), ...part.end] : [part]);

test('JSON highlighting and folding keep duplicate keys and exact lexical values', () => {
  const { text } = schemaDocumentPreview(String.raw`{"list":[{"id":90071992547409931,"flag":true,"message":"a\"b"}],"list":[]}`, false);
  const { parts, branchCount } = schemaPreviewParts(text, false);
  const tokens = expandedTokens(parts);
  assert.equal(tokens.map(token => token.text).join(''), text);
  assert.equal(branchCount, 3);
  assert.equal(parts[0].children.find(part => 'children' in part).label, '"list" array');
  assert.deepEqual(tokens.filter(token => token.syntax === 'key').map(token => token.text), ['"list"', '"id"', '"flag"', '"message"', '"list"']);
  assert.ok(tokens.some(token => token.syntax === 'number' && token.text === '90071992547409931'));
  assert.ok(tokens.some(token => token.syntax === 'literal' && token.text === 'true'));
});

test('XML folding keeps namespace attributes, comments, CDATA and inline text in order', () => {
  const { text } = schemaDocumentPreview('<?xml version="1.0"?><m:r xmlns:m="urn:example"><!--note--><p a="a=b">hello <m:b>world</m:b> <![CDATA[<fake/>]]></p><m:empty/></m:r>', true);
  const { parts, branchCount } = schemaPreviewParts(text, true);
  const tokens = expandedTokens(parts);
  assert.equal(tokens.map(token => token.text).join(''), text);
  assert.equal(branchCount, 3);
  assert.ok(tokens.some(token => token.syntax === 'attribute' && token.text === 'xmlns:m'));
  assert.ok(tokens.some(token => token.syntax === 'string' && token.text === '"a=b"'));
  assert.ok(tokens.some(token => token.syntax === 'comment' && token.text === '<!--note-->'));
  assert.ok(tokens.some(token => token.syntax === 'meta' && token.text === '<![CDATA[<fake/>]]>'));
  assert.ok(tokens.some(token => token.syntax === 'tag' && token.text === '</m:b'));
  assert.equal(schemaPreviewParts(`[${'0,'.repeat(5000)}0]`, false), undefined);
});
