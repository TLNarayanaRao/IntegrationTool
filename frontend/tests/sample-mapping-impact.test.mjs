import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

async function load(name, dependencies = {}) {
  const source = await readFile(new URL(`../src/${name}.ts`, import.meta.url), 'utf8');
  const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
  const exports = {};
  vm.runInNewContext(outputText, { exports, require: name => dependencies[name] });
  return exports;
}

const { sampleMappingImpact } = await load('sampleMappingImpact', {
  './ActivityEditor': {
    activityReferenceName: name => name,
    mappingImpactFields: node => node.fields,
    upstreamActivityDistances: node => new Map(node.distances),
    activityMappingIssues: node => node.missing ?? [],
  },
  './mapperLoopMappings': await load('mapperLoopMappings'),
});

const field = (path, type = 'string', repeating = false) => ({ path, type, repeating });
const contracts = ({ input = [], source = [], output = [] } = {}) => ({ input, source, output });

test('sample mapping warnings identify affected consumers, targets, and saved occurrences', () => {
  const parse = { id: 'Parse-JSON', name: 'Parse-JSON', type: 'json', config: {}, fields: contracts({ output: [
    field('items', 'object', true), field('items.code'), field('unchanged'),
  ] }) };
  const compose = { id: 'Compose', name: 'Compose', type: 'mapper', distances: [['Parse-JSON', 1]],
    fields: contracts({ input: [field('old'), field('items', 'object', true), field('items.code')], source: [field('label', 'string')] }),
    config: { mappings: [
      { target: 'old', source: '${last.label}' },
      { target: 'items', source: '${last.items}', operator: 'for-each', occurrenceId: 'two' },
      { target: 'items.code', source: 'code', occurrenceId: 'two' },
      { target: 'literal', source: 'concat("${last.items.code}", ${last.unchanged})' },
      { target: 'disabled', source: '${last.items.code}', enabled: false },
    ] } };
  const downstream = { id: 'End', name: 'End', type: 'end', distances: [['Parse-JSON', 2]],
    config: { inputMappings: { previous: '${activities.Parse-JSON.output.items[0].code}', unrelated: '${last.items.code}' } } };
  const before = { tasks: [{ id: 'task', activities: [parse, compose, downstream] }], resources: [], schemas: [] };
  const after = [{ ...before.tasks[0], activities: [
    { ...parse, fields: contracts({ output: [field('items', 'object'), field('unchanged')] }) },
    { ...compose, fields: contracts({ input: compose.fields.input.slice(1), source: [field('label', 'integer')] }) },
    downstream,
  ] }];

  const issues = sampleMappingImpact(before, after, []);
  assert.equal(issues.length, 4);
  const removed = issues.find(issue => issue.target.field.path === 'old');
  assert.match(removed.message, /Target old was removed.*Source label changed type/);
  assert.equal(removed.target.field.removed, true);
  assert.match(issues.find(issue => issue.target.field.path === 'items').message, /changed how many values/);
  const repeated = issues.find(issue => issue.target.field.path === 'items.code');
  assert.equal(repeated.target.field.occurrenceId, 'two');
  assert.match(repeated.message, /Source Parse-JSON.items.code was removed/);
  assert.equal(issues.find(issue => issue.target.field.path === 'previous').activityId, 'End');
  assert.equal(compose.config.mappings.length, 5);
});

test('sample warnings link only new required-input findings, even without saved bindings', () => {
  const old = {id:'Compose', name:'Compose', type:'mapper', config:{mappings:[]}, fields:contracts({input:[field('old')]}),
    missing:[{path:'old', error:'Existing problem'}]};
  const next = {...old, fields: contracts({input:[field('old'), {...field('added'), required:true}]}),
    missing:[...old.missing, {path:'added', target:{path:'added'}, error:'Map a value.'}]};
  const task = {id:'task', activities:[old]};
  const issues = sampleMappingImpact({tasks:[task], resources:[], schemas:[]}, [{...task, activities:[next]}], []);
  assert.equal(issues.length,1);
  assert.equal(issues[0].target.field.path,'added');
  assert.match(issues[0].message, /required input is missing/);
});
