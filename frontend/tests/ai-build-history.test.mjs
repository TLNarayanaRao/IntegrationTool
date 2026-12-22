import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = path => readFile(new URL(path, import.meta.url), 'utf8');
const asModule = source => 'data:text/javascript;base64,' + Buffer.from(
  ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText).toString('base64');
const versions = asModule(await read('../src/projectVersions.ts'));
const ai = await import(asModule((await read('../src/aiBuildHistory.ts')).replace('"./projectVersions"', JSON.stringify(versions))));

const memory = () => { const data = new Map(); return { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value) }; };

test('requirement history keeps the newest 20, without duplicates or blanks', () => {
  const store = memory();
  assert.deepEqual(ai.loadAiHistory(store), []);
  ai.rememberAiRequirement('  Host POST /orders and log each order.  ', store);
  ai.rememberAiRequirement('   ', store);
  ai.rememberAiRequirement('Poll SFTP every hour.', store);
  assert.deepEqual(ai.rememberAiRequirement('Host POST /orders and log each order.', store),
    ['Host POST /orders and log each order.', 'Poll SFTP every hour.']);
  for (let index = 0; index < 30; index++) ai.rememberAiRequirement(`Requirement ${index}`, store);
  const history = ai.loadAiHistory(store);
  assert.equal(history.length, ai.AI_HISTORY_LIMIT);
  assert.equal(history[0], 'Requirement 29');
});

test('broken or blocked storage never breaks AI Build', () => {
  assert.deepEqual(ai.loadAiHistory({ getItem: () => '{not json', setItem() {} }), []);
  assert.deepEqual(ai.loadAiHistory({ getItem: () => '{"a":1}', setItem() {} }), []);
  assert.deepEqual(ai.rememberAiRequirement('Log orders.', { getItem: () => null, setItem() { throw new Error('quota'); } }), ['Log orders.']);
  assert.deepEqual(ai.loadAiHistory(null), []);
  assert.equal(ai.historyLabel('a\n  b'), 'a b');
  assert.equal(ai.historyLabel('x'.repeat(200), 10), 'xxxxxxxxx…');
});

test('the changes summary counts what applying the draft adds, changes and removes', () => {
  const task = (id, activities) => ({ id, name: id, activities: activities.map(a => ({ id: a, name: a, type: 'log', config: {} })), transitions: [] });
  const current = { name: 'P', tasks: [task('Main', ['a', 'b']), task('Old', ['x'])], resources: [{ id: 'r1', name: 'HTTP' }], schemas: [] };
  const draft = { name: 'P', active_task_id: 'New', tasks: [task('Main', ['a', 'c']), task('New', ['y'])], resources: [{ id: 'r1', name: 'HTTP' }, { id: 'r2', name: 'Kafka' }], schemas: [] };
  const result = ai.aiDraftChanges(current, draft);
  assert.deepEqual([result.added, result.changed, result.removed], [3, 0, 2]);
  assert.deepEqual(result.changes.map(change => `${change.change} ${change.kind} ${change.name}`).sort(), [
    'added Activity c', 'added Connection Kafka', 'added Task New', 'removed Activity b', 'removed Task Old']);
  assert.equal(ai.aiDraftChanges(current, current).changes.length, 0);
});

test('AI Build sends the transports left out at install and gates partial verification', async () => {
  const main = await read('../src/main.tsx');
  assert.match(main, /excluded_groups: TRANSPORT_PALETTE_GROUPS\.filter\(group => !groupInstalled\(group, installedGroupNames\)\)/);
  assert.match(main, /generatedFailures \|\| \(partialVerification && !acceptPartial\)/);
  assert.match(main, /\{!!preview\.proposal\.databaseBindings\?\.length && <details open>/, 'a count of 0 must not render as "0"');
});
