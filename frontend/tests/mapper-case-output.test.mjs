import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const input = await readFile(new URL('../src/MapperTestCases.tsx', import.meta.url), 'utf8');
const source = ts.createSourceFile('MapperTestCases.tsx', input, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const declarations = source.statements.filter(node => ts.isFunctionDeclaration(node) &&
  ['compareMappingOutput','mappingOutput','exactJsonNumber','parseExactJson'].includes(node.name?.text));
const compiled = ts.transpileModule(declarations.map(node => node.getText(source)).join('\n'),
  { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { compareMappingOutput, mappingOutput } = await import(`data:text/javascript,${encodeURIComponent(compiled)}`);

test('uses structural equality for JSON and preserves array order', () => {
  assert.equal(compareMappingOutput('{"nested":{"b":2,"a":1}}', '{"nested":{"a":1,"b":2}}', 'json'), undefined);
  assert.match(compareMappingOutput('[1,2]', '[2,1]', 'json'), /differs/);
  assert.match(compareMappingOutput('', 'null', 'json'), /valid JSON/);
  assert.equal(mappingOutput({ output: null }), 'null');
});

test('compares text and XML literally after trimming outer whitespace', () => {
  assert.match(compareMappingOutput('1e2', '100', 'text'), /differs/);
  assert.match(compareMappingOutput('{"b":2,"a":1}', '{"a":1,"b":2}', 'text'), /differs/);
  assert.equal(compareMappingOutput('<result/>\n', '<result/>', 'xml'), undefined);
  assert.equal(compareMappingOutput('', mappingOutput({ outputText: '' }), 'text'), undefined);
});

test('compares large IDs and decimal numbers without rounding', () => {
  assert.match(compareMappingOutput('{"id":9007199254740992}', '{"id":9007199254740993}', 'json'), /differs/);
  assert.match(compareMappingOutput('0.1000000000000000001', '0.1000000000000000002', 'json'), /differs/);
  assert.equal(compareMappingOutput('[1200.00,0,-27.5]', '[12e2,-0e500,-275e-1]', 'json'), undefined);
  assert.match(compareMappingOutput('1e900', '2e900', 'json'), /differs/);
  assert.match(compareMappingOutput('"n1e0"', '1', 'json'), /differs/);
  assert.match(compareMappingOutput('{1:2}', '{"1":2}', 'json'), /valid JSON/);
  assert.equal(compareMappingOutput(String.raw`{"escaped\u0031":"a\"9007199254740993"}`, String.raw`{"escaped1":"a\"9007199254740993"}`, 'json'), undefined);
});
