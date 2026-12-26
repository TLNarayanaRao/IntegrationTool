import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

async function load(file) {
  const source = await readFile(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext}}).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
}
const {validateMapping} = await load('mappingValidation.ts');
const {completeMapping, mappingPathSuggestions} = await load('mappingCompletion.ts');

// Field names the backend produces and resolves: Unicode element names, XML text
// nodes, attributes and namespace-qualified keys (xml_names.xml_mapping_key).
const paths = ['input', 'input.Straße', 'input.Kunde.Größe', 'input.Order', 'input.Order.#text', 'input.Order.@id',
  'input.Order.Q~urn%3Aa~Line', 'input.Order.@Q~urn%3Ab~code', 'input.注文.番号'];

test('valid backend field paths are not reported as invalid mapping expressions', () => {
  for (const path of paths.slice(1)) {
    assert.equal(validateMapping(`\${${path}}`, 'string', paths), '', path);
    assert.equal(validateMapping(`concat(\${${path}}, "x")`, 'string', paths), '', path);
  }
  assert.equal(validateMapping('${input.Order.Q~urn%3Aa~Line[2]}', 'string', paths), '');
  // [-1] is the last item; the runtime and DataCompose both support it.
  assert.equal(validateMapping('${input.Order.Q~urn%3Aa~Line[-1]}', 'string', paths), '');
});

test('broken paths are still reported', () => {
  assert.match(validateMapping('${input.Order..id}', 'string', paths), /valid source field path/);
  assert.match(validateMapping('${input.Order id}', 'string', paths), /valid source field path/);
  assert.match(validateMapping('${input.Missing}', 'string', paths), /not found/);
  assert.equal(validateMapping("concat('x', ${connections.db.host})", 'string', paths), '', 'the short form of a property');
  assert.match(validateMapping('${nowhere.field}', 'string', paths), /Unknown mapping source/);
});

test('completion replaces a token that ends in a non-ASCII letter', () => {
  assert.equal(completeMapping('${input.Stra\u00df', '', '${input.Straße}'), '${input.Straße}');
  assert.equal(completeMapping('concat(${input.Kunde.Gr\u00f6', ', "x")', '${input.Kunde.Größe}'),
    'concat(${input.Kunde.Größe}, "x")');
  assert.equal(completeMapping('${input.Order.#te', '}', '${input.Order.#text}'), '${input.Order.#text}');
});

test('path suggestions match Unicode and XML text tokens', () => {
  assert.ok(mappingPathSuggestions(paths, '${input.Kunde.Gr').includes('input.Kunde.Größe'));
  assert.ok(mappingPathSuggestions(paths, '${input.注').includes('input.注文'));
  assert.ok(mappingPathSuggestions(paths, '${input.Order.#').includes('input.Order.#text'));
});
