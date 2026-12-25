import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
const moduleUrl = source => `data:text/javascript;base64,${Buffer.from(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString('base64')}`;
const snippets = moduleUrl(await read('activitySnippets.ts'));
const { followRenamedActivities } = await import(moduleUrl((await read('debugBreakpoints.ts')).replace('"./activitySnippets"', JSON.stringify(snippets))));
const tasks = (...ids) => [{ id: 'main', activities: ids.map(id => ({ id })) }, { id: 'sub', activities: [{ id: 'Map' }] }];
const rule = (task_id, activity_id, condition = '') => ({ task_id, activity_id, phase: 'before', mode: 'pause', condition, every: 1, log_expression: '${Map.id}' });

test('breakpoints follow a renamed activity and its Undo', () => {
  const rules = [rule('main', 'Map', '${Map.total} > 1'), rule('main', 'Log', '${Map.id}'), rule('sub', 'Map')];
  const before = tasks('Start', 'Map', 'Log'), after = tasks('Start', 'Compose', 'Log');
  const next = followRenamedActivities(rules, before, after);
  assert.deepEqual(next.map(item => [item.activity_id, item.condition, item.log_expression]), [
    ['Compose', '${Compose.total} > 1', '${Compose.id}'], ['Log', '${Compose.id}', '${Compose.id}'], ['Map', '', '${Map.id}']]);
  assert.deepEqual(followRenamedActivities(next, after, before), rules);
});

test('adding, deleting or reordering activities leaves breakpoints alone', () => {
  const rules = [rule('main', 'Map')];
  for (const after of [tasks('Start', 'Map', 'Log', 'End'), tasks('Start', 'Log'), tasks('Map', 'Start', 'Log')])
    assert.equal(followRenamedActivities(rules, tasks('Start', 'Map', 'Log'), after), rules);
});

test('cut keeps names, selected text can be copied, and read-only tasks report it', async () => {
  const main = (await read('main.tsx')).replaceAll('\r\n', '\n');
  assert.match(main, /clipboard\.cut \? item\.name : `\$\{item\.name\}-Copy`/);
  assert.match(main, /key === "c" && text\?\.toString\(\)\.trim\(\) && !text\.anchorNode\?\.parentElement\?\.closest\("\.canvas"\)\) return;/);
  assert.match(main, /const insertActivities = [^\n]+\n    if \(taskReadOnly\(\)\) return;/);
  assert.match(main, /const deleteSelectedActivity = async \(cut = false\) => \{\n    if \(taskReadOnly\(\)\) return;/);
});
