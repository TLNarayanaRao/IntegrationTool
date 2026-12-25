import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/projectVersions.ts', import.meta.url), 'utf8');
const { restoreTask } = await import('data:text/javascript;base64,' + Buffer.from(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString('base64'));
const task = (id, note, resourceId) => ({ id, name: id, activities: [{ id: 'a', config: { note, resourceId } }] });

test('one task is restored and the rest of the project stays', () => {
  const version = { tasks: [task('A', 'old', 'db'), task('B', 'old')], resources: [{ id: 'db', name: 'DB' }, { id: 'mq', name: 'MQ' }], schemas: [] };
  const current = { name: 'P', tasks: [task('A', 'new'), task('B', 'new')], resources: [{ id: 'x' }], schemas: [] };
  const next = restoreTask(current, version, 'A');
  assert.deepEqual(next.tasks.map(item => item.activities[0].config.note), ['old', 'new']);
  assert.deepEqual(next.resources.map(item => item.id), ['x', 'db'], 'only the deleted connection the task uses comes back');
  assert.equal(current.tasks[0].activities[0].config.note, 'new');
});

test('a deleted task comes back, an existing connection is not replaced and unknown or library tasks change nothing', () => {
  const version = { tasks: [task('A', 'old', 'db'), { ...task('L', 'old'), library_origin: { alias: 'lib' } }], resources: [{ id: 'db', name: 'Old' }] };
  const current = { tasks: [task('B', 'new')], resources: [{ id: 'db', name: 'New' }] };
  const next = restoreTask(current, version, 'A');
  assert.deepEqual(next.tasks.map(item => item.id), ['B', 'A']);
  assert.deepEqual(next.resources, [{ id: 'db', name: 'New' }]);
  assert.equal(restoreTask(current, version, 'L'), current);
  assert.equal(restoreTask(current, version, 'missing'), current);
});
