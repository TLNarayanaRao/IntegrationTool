import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const source = await readFile(new URL('../src/mappingCompletion.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { completeMapping, completionExpected, loopFocusSuggestions, mappingPathSuggestions } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
test('completes plain, wrapped and XML attribute paths', () => {
  assert.equal(completeMapping('Order.customer.na', '', '${Order.customer.name}'), '${Order.customer.name}');
  assert.equal(completeMapping('${Order.customer.na', '}', '${Order.customer.name}'), '${Order.customer.name}');
  assert.equal(completeMapping('Order.@i', '', '${Order.@id}'), '${Order.@id}');
});
test('preserves surrounding function arguments and nested mapping expressions', () => {
  assert.equal(completeMapping('concat(${Order.na', '}, "!")', '${Order.name}'), 'concat(${Order.name}, "!")');
  assert.equal(completeMapping('upper', '', 'upperCase($value)'), 'upperCase($value)');
});

test('offers only the available repeating focus expressions and inserts them without a reference wrapper', () => {
  const scope = ['input.rows', '.', '..', 'current()', 'position()', 'current-group()'];
  assert.deepEqual(loopFocusSuggestions(scope, '.').map(item => item.insert), ['.', '..']);
  assert.deepEqual(loopFocusSuggestions(scope, 'current-g').map(item => item.insert), ['current-group()']);
  assert.deepEqual(loopFocusSuggestions(['input.rows'], 'position'), []);
  assert.equal(completeMapping('concat(', ', "!")', 'current()'), 'concat(current(), "!")');
  assert.deepEqual(loopFocusSuggestions(scope, 'concat("label", pos').map(item => item.insert), ['position()']);
  assert.deepEqual(loopFocusSuggestions(scope, 'concat("label", ', true).map(item => item.insert), scope.slice(1));
  for (const prefix of ['"current', "xpath('pos", '${pos', 'current()/pos']) {
    assert.deepEqual(loopFocusSuggestions(scope, prefix, true), []);
  }
});

test('dot in the reported SAP expression suggests schema children', () => {
  const paths = ['IDoc-Parser.SAPIDoc.CUSTOM01.IDOC.ROW.VALUE', 'IDoc-Parser.format'];
  const suggestions = mappingPathSuggestions(paths, '${IDoc-Parser.SAPIDoc.');
  assert.equal(suggestions[0], 'IDoc-Parser.SAPIDoc.CUSTOM01');
  assert.ok(suggestions.includes('IDoc-Parser.SAPIDoc.CUSTOM01.IDOC'));
  assert.ok(!suggestions.includes('IDoc-Parser.format'));
  assert.equal(completeMapping('${IDoc-Parser.SAPIDoc.', '}', '${IDoc-Parser.SAPIDoc.CUSTOM01}'), '${IDoc-Parser.SAPIDoc.CUSTOM01}');
});

test('suggestions support plain paths and paths inside functions without SAP assumptions', () => {
  const paths = ['Read-JSON.customer.address.city', 'Read-JSON.customer.@id'];
  assert.equal(mappingPathSuggestions(paths, 'Read-JSON.customer.')[0], 'Read-JSON.customer.@id');
  assert.ok(mappingPathSuggestions(paths, 'concat(${Read-JSON.customer.address.').includes('Read-JSON.customer.address.city'));
});

test('the compact mapping field retains autocomplete and Enter validation', async () => {
  const editor = await readFile(new URL('../src/ActivityEditor.tsx', import.meta.url), 'utf8');
  assert.match(editor, /<MappingExpressionInput value=\{editableExpression\}[^>]*paths=\{completionPaths\}[^>]*onCommit=\{commitMapping\}/);
  assert.doesNotMatch(editor, /className="mapping-(?:constant|function)-editor"/);
});

test('nested task groups infer relative collection fields and suggest the enclosing item', async () => {
  const editor = await readFile(new URL('../src/ActivityEditor.tsx', import.meta.url), 'utf8');
  const ast = ts.createSourceFile('ActivityEditor.tsx', editor, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const functions = ast.statements.filter(node => ['activityGroupVariables', 'mappingFocusPaths', 'mappingIterationPaths'].includes(node.name?.text));
  const compiled = ts.transpileModule(functions.map(node => node.getText(ast)).join('\n'), {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText.replace('export function', 'function');
  const { activityGroupVariables, mappingFocusPaths, mappingIterationPaths } = new Function('boundaryFields',
    `${compiled}\nreturn { activityGroupVariables, mappingFocusPaths, mappingIterationPaths };`)(() => [
    { key: 'orders.order.id', type: 'string' },
    { key: 'orders.order.lines.line.sku', type: 'string' },
  ]);
  const groups = [
    { id: 'orders', name: 'Orders', type: 'iterate', member_activity_ids: ['outer'], config: { source: '${input.orders.order}' } },
    { id: 'lines', name: 'Lines', type: 'for_each', parent_group_id: 'orders', member_activity_ids: ['inner'], config: { source: 'current-element()/lines/line' } },
  ];
  const row = { kind: 'field', field: { path: 'value' }, ancestors: [] };
  const inner = activityGroupVariables({ id: 'inner' }, { groups });
  assert.deepEqual(inner.find(variable => variable.name === 'currentElement').fields, [{ key: 'sku', type: 'string' }]);
  assert.deepEqual(loopFocusSuggestions(mappingFocusPaths(row, new Map(), inner), 'parent').map(item => item.insert), ['parent-item()']);

  const outer = activityGroupVariables({ id: 'outer' }, { groups });
  assert.ok(!mappingFocusPaths(row, new Map(), outer).includes('parent-item()'));
  assert.ok(mappingFocusPaths({ ...row, ancestors: ['mappingLoop'] }, new Map([['mappingLoop', {}]]), outer).includes('parent-item()'));
  const child = { ...row, ancestors: ['mappingLoop'] };
  const scopes = new Map([['mappingLoop', {}]]);
  assert.deepEqual(mappingIterationPaths([row, child], scopes, []), ['current-element()']);
  assert.deepEqual(mappingIterationPaths([row, child], scopes, outer), ['current-element()', 'parent-item()']);
});

test('Enter applies the highlighted suggestion only while the typed text is unfinished', () => {
  const paths = ['input.order.id', 'input.order.identifier', '.', '..'];
  for (const typed of ['fal', 'conc', 'input.ord', '${input.ord', 'concat(${input.order.id}, upp', 'xpath2("flo', '${input.order.id} and pos', 'total and cou', '..'])
    assert.equal(completionExpected(typed, paths), true, typed);
  for (const typed of ['', 'false', 'True', '10', '-2.5', '2026-12-24', 'input.order.id', '${input.order.id}', 'Order confirmed for', 'Hello, wor', 'concat('])
    assert.equal(completionExpected(typed, paths), false, typed);
});

test('the highlighted row and the Enter key use the same rule', async () => {
  const source = await readFile(new URL('../src/MappingExpressionInput.tsx', import.meta.url), 'utf8');
  assert.match(source, /event\.key === "Enter" && \(!open \|\| activeOption < 0\)/);
  assert.match(source, /background: i === activeOption/);
  assert.match(source, /const highlighted = completionSelected \|\| \(typed && completionExpected\(prefix, paths\)\)/);
});
