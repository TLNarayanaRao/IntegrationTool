import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

// DataCompose round 17: record-shaping functions. The backend runs every example in
// mapper-function-examples.json in Map & Test, Run, Debug and the exported engine
// (backend/tests/test_python_mapper_parity.py function matrix); these checks keep the
// editor catalog, help examples and "Try it" requests consistent with it.
const load = async (file) => {
  const source = await readFile(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
  return import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));
};
const catalog = await load('mapper-functions.ts');
const tools = await load('mapperEditorTools.ts');
const examples = JSON.parse(await readFile(new URL('../src/mapper-function-examples.json', import.meta.url), 'utf8'));

const R17 = { nestRecords: 'Collection', validateRecords: 'Collection', flattenObject: 'Document', unflattenObject: 'Document' };

test('record-shaping functions have catalog entries, help text and examples', () => {
  const names = new Map(catalog.mapperFunctionCatalog.map(item => [item.name, item]));
  for (const [name, category] of Object.entries(R17)) {
    const entry = names.get(name);
    assert.ok(entry, name);
    assert.equal(entry.category, category, name);
    assert.ok(entry.signature.startsWith(name + '('), name);
    assert.ok(entry.description.length > 80, name);
    assert.ok(entry.template.startsWith(name + '($value'), name);
    assert.ok(entry.pipeline.startsWith(name + '('), name);
    assert.ok(Array.isArray(examples[name]?.args) && 'result' in examples[name], `${name} example`);
    assert.match(catalog.functionBindingSupport(name), /Visual mapping execution only/, name);
  }
});

test('the examples show the integration shapes users expect', () => {
  const nested = examples.nestRecords.result;
  assert.deepEqual(nested.map(order => [order.orderId, order.lines.length]), [['A1', 2], ['B2', 1]]);
  assert.deepEqual(Object.keys(examples.flattenObject.result), ['id', 'customer.name', 'lines[1].sku', 'lines[2].sku']);
  // unflattenObject is the inverse of flattenObject.
  assert.deepEqual(examples.unflattenObject.args[0], examples.flattenObject.result);
  assert.deepEqual(examples.unflattenObject.result, examples.flattenObject.args[0]);
  const checked = examples.validateRecords.result;
  assert.equal(checked.accepted.length + checked.rejected.length, examples.validateRecords.args[0].length);
  assert.equal(checked.errorCount, checked.rejected.reduce((total, row) => total + row.errors.length, 0));
  assert.deepEqual(checked.rejected[0].errors.map(error => error.rule), ['required', 'range']);
});

test('Try it sends the help example to the engine as sample input references', () => {
  const request = tools.builtInTrialRequest('nestRecords', JSON.stringify(examples.nestRecords.args));
  assert.equal(request.error, undefined);
  assert.equal(request.body.mappings[0].source, 'nestRecords(${input[1]}, ${input[2]}, ${input[3]})');
  assert.deepEqual(JSON.parse(request.body.inputJson), examples.nestRecords.args);
  const flatten = tools.builtInTrialRequest('flattenObject', JSON.stringify(examples.flattenObject.args));
  assert.equal(flatten.body.mappings[0].source, 'flattenObject(${input[1]}, ${input[2]}, ${input[3]})');
});
