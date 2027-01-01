// Every activity of the palette: its settings, defaults, choices and outputs fit together.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {dataContractsCode} from './data-contracts-source.mjs';

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
const [source, main, defaults, sample] = await Promise.all(['ActivityEditor.tsx', 'main.tsx', 'activityDefaults.ts', 'mapperSchemaSample.ts'].map(read));
const ast = ts.createSourceFile('editor.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const names = ['f', 'd', 'commonErrors', 'HTTP_METHODS', 'isMapperActivity', 'activityContract', 'resolvedActivityContract', 'mapperSchemaFields', 'transformSchemaFields', 'schemaDataFields', 'httpRequestFields'];
const context = vm.createContext({});
vm.runInContext(await dataContractsCode(), context);
const plain = code => ts.transpileModule(code.replace(/^import .*$/gm, '').replace(/^export /gm, ''), {compilerOptions: {target: ts.ScriptTarget.ES2022}}).outputText;
vm.runInContext(plain([sample, ...ast.statements.filter(item => names.includes(item.name?.text) || item.declarationList?.declarations.some(entry => names.includes(entry.name.text)))
 .map(item => item.getText(ast))].join('\n')), context);
vm.runInContext(`var preferredJmsConnection = resources => resources.find(item => item.type === 'jms');\nvar securityActivityDefaults = () => ({});\nvar selectedSchemaText = content => content;\n${plain(defaults)}`, context);
const contract = (type, config) => context.activityContract({type, config});

const palette = new Map();
for (const [, type, operation] of main.matchAll(/type:\s*"(\w+)",\s*operation:\s*"(\w*)"/g)) palette.set(`${type}.${operation}`, {type, operation});
for (const [, items, type] of main.matchAll(/items:\s*\[(.*?)\]\.map\(\s*\(\[operation, label, asset\]\)\s*=>\s*\(\{ type: "(\w+)"/gs))
 for (const [, operation] of items.matchAll(/\[\s*"(\w+)",/g)) palette.set(`${type}.${operation}`, {type, operation});
const resources = ['ems', 'jms', 'kafka', 'pubsub', 'amqp', 'jdbc', 'snowflake', 'sap', 'http', 'ftp', 'sftp'].map(type => ({id: `${type}-1`, type, config: {}}));
const initial = entry => context.defaultActivityConfig(entry, {resources, callTarget: 'sub', advanced: {}});
const valueOf = option => option?.value ?? option;

test('the palette is read completely', () => assert.ok(palette.size > 200, String(palette.size)));

test('every activity has one field for each setting, with a label', () => {
 const wrong = [];
 for (const [name, entry] of palette) {
  const {configuration, input, output} = contract(entry.type, initial(entry));
  for (const [part, fields] of Object.entries({configuration, input, output})) {
   const shown = fields.filter(field => !field.when || field.when(initial(entry))).map(field => field.key);
   for (const key of new Set(shown.filter((value, index) => shown.indexOf(value) !== index))) wrong.push(`${name} ${part} repeats ${key}`);
   for (const field of fields) if (!field.key || !String(field.label || '').trim()) wrong.push(`${name} ${part}: ${JSON.stringify(field)}`);
  }
 }
 assert.deepEqual(wrong, []);
});

test('conditions and choices work with new, empty and property-bound settings', () => {
 const wrong = [];
 for (const [name, entry] of palette) for (const config of [initial(entry), {operation: entry.operation}]) {
  const keys = Array.from(contract(entry.type, config).configuration, field => field.key);
  const all = value => Object.fromEntries(keys.map(key => [key, value]));
  for (const current of [config, {...all('${properties.a}'), operation: entry.operation}, {...config, ...all(null), operation: entry.operation}])
   for (const field of contract(entry.type, current).configuration) {
    try { field.when?.(current); } catch (error) { wrong.push(`${name}.${field.key}: ${error.message}`); }
    if (field.type === 'select' && !field.options?.length) wrong.push(`${name}.${field.key} has no choices`);
   }
 }
 assert.deepEqual(wrong, []);
});

test('a new activity starts with a value that its list offers', () => {
 const wrong = [];
 for (const [name, entry] of palette) {
  const config = initial(entry);
  for (const field of contract(entry.type, config).configuration) {
   const value = config[field.key];
   if (field.type !== 'select' || value === undefined || value === '' || String(value).startsWith('${')) continue;
   if (!Array.from(field.options).some(option => String(valueOf(option)) === String(value))) wrong.push(`${name}.${field.key} = ${value}`);
  }
 }
 assert.deepEqual(wrong, []);
});

test('the outputs of Transform are those of its target schema', () => {
 const outputs = (config, schemas = []) => Array.from(context.resolvedActivityContract({type: 'script_transform', config}, {activities: []}, [], schemas).output, field => field.key);
 const schema = JSON.stringify({type: 'object', properties: {orderId: {type: 'string'}, total: {type: 'number'}}});
 assert.deepEqual(outputs({}), []);
 assert.deepEqual(outputs({targetSchemaText: schema}), ['orderId', 'total']);
 assert.deepEqual(outputs({targetSchemaId: 's'}, [{id: 's', name: 'Order', format: 'json', content: schema}]), ['orderId', 'total']);
});

test('only JDBC activities that run a statement ask for one', () => {
 const line = main.split('\n').find(text => text.includes('has no SQL statement'));
 const exempt = JSON.parse(line.match(/!(\[[^\]]+\])\.includes\(operation\)/)[1]);
 for (const operation of ['metadata', 'health_check', 'call']) assert.ok(exempt.includes(operation), operation);
});
