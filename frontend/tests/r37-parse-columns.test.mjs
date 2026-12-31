import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const load = async name => {
  const source = await readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
};
const { markOpenPaths, validateMapping } = await load('mappingValidation.ts');
const editor = await readFile(new URL('../src/ActivityEditor.tsx', import.meta.url), 'utf8');

test('[*] is every item of a list', () => {
  const paths = ['input', 'Parse', 'Parse.records', 'Parse.records.id', 'activities.p.output.records.id'];
  for (const value of ['${Parse.records[*].id}', 'sum(${Parse.records[*].id})', '${activities.p.output.records[*].id}', '${Parse.records[-1].id}'])
    assert.equal(validateMapping(value, 'any', paths), '', value);
  assert.match(validateMapping('${Parse.records[*].nope}', 'any', paths), /not found/);
  assert.match(validateMapping('${Parse.records[x].id}', 'any', paths), /valid source field path/);
});

test('a CSV header can hold more columns than the configuration names', () => {
  const paths = ['Parse', 'Parse.records', 'Parse.records.id', 'Parse.done'];
  assert.match(validateMapping('${Parse.records.extra}', 'any', markOpenPaths([...paths], new Set(['Parse.records']))), /not found/);
  const open = markOpenPaths([...paths], new Set(['Parse.records.*']));
  assert.equal(validateMapping('${Parse.records.extra}', 'any', open), '');
  assert.match(validateMapping('${Parse.recrods.id}', 'any', open), /not found/);
});

test('a list without declared items accepts its fields, such as the rows of a query', () => {
  const paths = ['Query', 'Query.rows', 'Query.rowCount'];
  assert.equal(validateMapping('${Query.rows.id}', 'any', markOpenPaths([...paths], new Set(['Query.rows']))), '');
  assert.match(editor, /\["xml", "json", "object", "any", "array"\]\.includes/);
});

test('columns named in a Data activity or a shared Data Format become fields', () => {
  const source = editor.slice(editor.indexOf('function flatColumnFields'), editor.indexOf('function resolvedActivityContract'));
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;
  const columns = new Function('d', `${compiled}; return flatColumnFields;`)((key, label, type) => `${key}:${type}`);
  assert.deepEqual(columns({ fields: 'id, name,amount', fieldTypes: 'integer,string' }, []), ['records.id:integer', 'records.name:string', 'records.amount:string']);
  assert.deepEqual(columns({ fields: '' }, []), []);
  assert.deepEqual(columns({ fields: 'a.b', nestedRecords: true }, []), []);
  const format = [{ id: 'f', name: 'F', content: JSON.stringify({ dataFormat: { fields: 'x,y', fieldTypes: 'date' } }) }, { id: 'bad', content: '{' }];
  assert.deepEqual(columns({ dataFormatId: 'F', fields: 'old' }, format), ['records.x:date', 'records.y:string']);
  assert.deepEqual(columns({ dataFormatId: 'bad' }, format), []);
});
