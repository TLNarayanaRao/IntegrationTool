import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const load = async (file) => {
  const source = await readFile(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
  return import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));
};
const tools = await load('mapperEditorTools.ts');
const catalog = await load('mapper-functions.ts');
const examples = JSON.parse(await readFile(new URL('../src/mapper-function-examples.json', import.meta.url), 'utf8'));

const NEW_FUNCTIONS = ['regexExtract', 'regexExtractAll', 'titleCase', 'camelCase', 'snakeCase', 'kebabCase', 'splitTrim',
  'stripAccents', 'truncate', 'convertTimeZone', 'toEpoch', 'fromEpoch', 'addBusinessDays', 'businessDaysBetween', 'isoWeek',
  'dayOfWeek', 'lastDayOfMonth', 'isDate', 'roundDecimal', 'formatNumber', 'parseNumber', 'switchCase', 'nullIf', 'isBlank',
  'orderBy', 'zip', 'minBy', 'maxBy', 'averageBy', 'countBy', 'hmac'];

test('every new mapper function has a catalog entry, help text and an engine-checked example', () => {
  const names = new Map(catalog.mapperFunctionCatalog.map(item => [item.name, item]));
  for (const name of NEW_FUNCTIONS) {
    const entry = names.get(name);
    assert.ok(entry, name);
    assert.ok(entry.signature.startsWith(name + '('), name);
    assert.ok(entry.description.length > 30, name);
    assert.ok(entry.template.includes(name + '('), name);
    assert.ok(examples[name] && Array.isArray(examples[name].args), `${name} example`);
  }
  assert.equal(names.size, catalog.mapperFunctionCatalog.length, 'catalog names are unique');
  for (const name of Object.keys(examples)) assert.ok(names.has(name), `example ${name} has a catalog entry`);
});

test('XSLT binding support lists only catalog functions and marks runtime-only functions', () => {
  const names = new Set(catalog.mapperFunctionCatalog.map(item => item.name));
  for (const name of catalog.xsltBindingFunctions) assert.ok(names.has(name), name);
  assert.match(catalog.functionBindingSupport('upperCase'), /Available/);
  assert.match(catalog.functionBindingSupport('formatNumber'), /Visual mapping execution only/);
  for (const name of NEW_FUNCTIONS) assert.equal(catalog.xsltBindingFunctions.has(name), false, name);
});

test('built-in function trials pass JSON arguments as sample input references', () => {
  const prepared = tools.builtInTrialRequest('padLeft', '["42", 5, "0"]');
  assert.deepEqual(prepared.body.mappings, [{ target: 'result', source: 'padLeft(${input[1]}, ${input[2]}, ${input[3]})' }]);
  assert.equal(prepared.body.inputJson, '["42",5,"0"]');
  assert.deepEqual(prepared.body.options, { nullPolicy: 'keep' });
  const lookup = tools.builtInTrialRequest('lookupTable', '["US", "countries"]', { countries: { US: 'United States' } });
  assert.deepEqual(lookup.body.options.lookupTables, { countries: { US: 'United States' } });
  assert.equal(tools.builtInTrialRequest('uuid', '[]').body.mappings[0].source, 'uuid()');
});

test('built-in function trials reject malformed input before calling the server', () => {
  assert.match(tools.builtInTrialRequest('trim', '["a"').error, /valid JSON array/);
  assert.match(tools.builtInTrialRequest('trim', '{"a":1}').error, /JSON array/);
  assert.match(tools.builtInTrialRequest('trim', JSON.stringify(Array(33).fill(1))).error, /at most 32/);
  assert.match(tools.builtInTrialRequest('x); drop(', '[]').error, /cannot be evaluated/);
});

test('trial results show the evaluated value, including null and unicode text', () => {
  assert.equal(tools.trialResult({ output: { result: 'Crème' } }), '"Crème"');
  assert.equal(tools.trialResult({ output: { result: null } }), 'null');
  assert.equal(tools.trialResult({ output: {} }), 'null');
  assert.equal(tools.trialResult({ output: { result: [1, 2] } }), '[\n  1,\n  2\n]');
  assert.equal(tools.trialResult({ outputText: '<r/>' }), '<r/>');
});

test('required target coverage summarizes complete, missing and truncated lists', () => {
  assert.deepEqual(tools.requiredCoverageSummary([], 0), { complete: true, text: '', hidden: 0, paths: [] });
  assert.equal(tools.requiredCoverageSummary([], 1).text, 'All 1 required target field is mapped.');
  assert.equal(tools.requiredCoverageSummary([], 3).text, 'All 3 required target fields are mapped.');
  const missing = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map(path => ({ path }));
  const summary = tools.requiredCoverageSummary(missing, 9);
  assert.equal(summary.complete, false);
  assert.equal(summary.text, '7 required targets are not mapped');
  assert.deepEqual(summary.paths, ['a', 'b', 'c', 'd', 'e']);
  assert.equal(summary.hidden, 2);
  assert.equal(tools.requiredCoverageSummary([{ path: 'order.id' }], 2).text, '1 required target is not mapped');
});
