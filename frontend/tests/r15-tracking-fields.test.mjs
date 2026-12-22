// Tracked fields (business keys): Studio validation mirrors backend/app/tracked_fields.py,
// the editor is lazy-loaded through ModalLayer, and Run/Debug/history show recorded values.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const load = async name => {
  const source = await readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
  const output = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}}).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(output).toString('base64')}`);
};
const tracked = await load('trackedFields.ts');
const read = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');

test('references parse like the runtime', () => {
  assert.deepEqual(tracked.parseTrackedReference('${input.order.id}'), {root: 'input', path: ['order', 'id']});
  assert.deepEqual(tracked.parseTrackedReference("${activities.Parse.output.records[0]['order id']}"),
    {root: 'activities', path: ['Parse', 'output', 'records', 0, 'order id']});
  assert.deepEqual(tracked.parseTrackedReference('input.order.id'), {root: 'input', path: ['order', 'id']});
  assert.deepEqual(tracked.parseTrackedReference('${IDoc-Parser.E1EDK01.BELNR}'), {root: 'IDoc-Parser', path: ['E1EDK01', 'BELNR']});
  for (const [expression, message] of [['', /Enter a reference/], ['${properties.password}', /credentials/], ['${input..id}', /empty path/],
    ['${input.id.}', /empty path/], ['${input.a[x]}', /brackets/], ['upper(${input.a})', /not supported/], ['${input.a b}', /Unexpected/],
    ['${activities}', /Name the activity/], ['${input.' + 'a.'.repeat(40) + 'b}', /segments/], ['x'.repeat(501), /longer/]]) {
    assert.throws(() => tracked.parseTrackedReference(expression), message, expression.slice(0, 40));
  }
});

test('field lists are validated before saving', () => {
  const ok = [{name: 'orderNumber', expression: '${input.order.id}'}, {name: 'customer.id', expression: '${activities.map.output.c}', mask: true}];
  assert.deepEqual(tracked.trackedFieldProblems(ok, ['map', 'Map']), []);
  const problems = tracked.trackedFieldProblems([{name: '1bad', expression: '${input.a}'}, {name: 'a', expression: '${input.a}'},
    {name: 'A', expression: '${input.b}'}, {name: 'c', expression: '${secrets.x}'}, {name: 'd', expression: '${activities.ghost.output.x}'}], ['map']);
  assert.equal(problems.length, 4, problems.join('\n'));
  assert.ok(problems.some(problem => problem.includes('no activity "ghost"')));
  assert.ok(problems.every(problem => !problem.endsWith('..')));
  assert.match(tracked.trackedFieldProblems(Array.from({length: 21}, (_, i) => ({name: `f${i}`, expression: '${input.a}'})))[0], /at most 20/);
});

test('suggestions cover input, variables and every activity output', () => {
  const values = tracked.trackedFieldSuggestions({task_variables: [{name: 'total'}],
    activities: [{id: 'start', type: 'start'}, {id: 'Parse-Order', type: 'json'}, {id: 'odd id', type: 'xml'}, {id: 'end', type: 'end'}]});
  assert.deepEqual(values, ['${input.}', '${vars.total}', '${activities.start.output.}', '${activities.Parse-Order.output.}', "${activities['odd id'].output.}"]);
  assert.equal(tracked.trackedFieldLabel({name: 'card', value: '…1111', masked: true}), 'card = …1111 (masked)');
});

test('fields picked in the Data panel become tracked-field references', () => {
  const activities = [{id: 'start', name: 'Start'}, {id: 'parse-1', name: 'Parse Orders'}, {id: 'odd id', name: 'Lookup'}];
  const pick = (expression, taken) => tracked.trackedFieldBrowsedValue(expression, activities, taken);
  assert.deepEqual(pick('${input.order.id}'), {expression: '${input.order.id}', name: 'id'});
  assert.deepEqual(pick('${vars.total}'), {expression: '${vars.total}', name: 'total'});
  // The Data panel names an activity by its reference name; the tracked field uses its stable id.
  assert.deepEqual(pick('${Parse-Orders.records.orderNumber}'), {expression: '${activities.parse-1.output.records.orderNumber}', name: 'orderNumber'});
  assert.deepEqual(pick('${Lookup.code}'), {expression: "${activities['odd id'].output.code}", name: 'code'});
  assert.deepEqual(pick('${Parse-Orders}'), {expression: '${activities.parse-1.output}', name: 'parse-1'});
  assert.deepEqual(pick('${input.order.id}', ['id', 'ID2']), {expression: '${input.order.id}', name: 'id3'});
  for (const [expression, message] of [['__mina_constant__:true', /constant/], ['upperCase(${input.a})', /single field/],
    ['${properties.apiKey}', /credentials/], ['${last.a}', /own output/], ['${Ghost.a}', /isn't an activity/], ['current-element()', /single field/]]) {
    assert.match(pick(expression).error || '', message, expression);
  }
});

test('the editor offers the Data panel for picking values', async () => {
  const dialog = await read('TrackedFieldsDialog.tsx');
  assert.match(dialog, /<DataSourcePane dataOnly /);
  assert.match(dialog, /onDrop=\{event =>/);
  assert.match(dialog, /upstreamActivitySources\(end, task/);
  // The Data panel's rows are <button>s: inside a <form> a click would submit and close the dialog.
  assert.doesNotMatch(dialog, /<form[\s>]/);
  assert.doesNotMatch(dialog, /type="submit"/);
  assert.match(dialog, /event\.key !== "Enter"/, 'Enter in a field still saves');
  assert.match(dialog, /!row\.name\.trim\(\) \|\| row\.autoName/, 'a typed name is kept, a picked one follows the newest pick');
  const main = await read('main.tsx');
  assert.match(main, /<TrackedFieldsDialog key=\{owner\.id\} task=\{owner\} project=\{project\}/);
  const editor = await read('ActivityEditor.tsx');
  assert.match(editor, /dataOnly = false, insertLabel = "Insert selected"/);
});

test('the editor is lazy-loaded, uses ModalLayer and stays keyboard accessible', async () => {
  const main = await read('main.tsx');
  assert.match(main, /const TrackedFieldsDialog = deferredDialog\(\(\) => import\("\.\/TrackedFieldsDialog"\)\);/);
  assert.doesNotMatch(main, /import TrackedFieldsDialog/);
  assert.match(main, /tracked-fields-button/);
  assert.match(main, /tracked_fields\?: TrackedField\[\]/);
  const dialog = await read('TrackedFieldsDialog.tsx');
  assert.match(dialog, /<ModalLayer onEscape=\{onClose\}>/);
  assert.match(dialog, /role="dialog" aria-modal="true"/);
  assert.match(dialog, /aria-invalid=/);
  assert.match(dialog, /aria-describedby=/);
  assert.match(dialog, /<datalist/);
  const css = await read('tracked-fields.css');
  for (const variable of ['--line', '--panel', '--text', '--muted', '--accent', '--surface']) assert.ok(css.includes(`var(${variable})`), variable);
  assert.doesNotMatch(css, /#[0-9a-f]{3,6}\b/i, 'theme variables only');
});

test('Run, Debug and history show the recorded values', async () => {
  const main = await read('main.tsx');
  assert.match(main, /<TrackedFieldChips fields=\{debugState \? debugState\.trackedFields : runtimeState\?\.tracked_fields/);
  const history = await read('ExecutionHistory.tsx');
  assert.match(history, /<TrackedFieldChips fields=\{detail\.trackedFields\}\/>/);
  assert.match(history, /aria-label="Filter by business key value"/);
  const chips = await read('TrackedFieldChips.tsx');
  assert.match(chips, /if \(!fields\?\.length\) return null;/);
});
