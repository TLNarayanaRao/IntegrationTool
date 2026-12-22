// Right-click on a project tab (beside the MINA logo): close this, others, all, left, right.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/projectTabClose.ts', import.meta.url), 'utf8');
const output = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}}).outputText;
const {projectTabCloseTargets} = await import(`data:text/javascript;base64,${Buffer.from(output).toString('base64')}`);

test('each command picks the right tabs', () => {
  const ids = ['a', 'b', 'c', 'd'];
  assert.deepEqual(projectTabCloseTargets(ids, 'b', 'one'), ['b']);
  assert.deepEqual(projectTabCloseTargets(ids, 'b', 'others'), ['a', 'c', 'd']);
  assert.deepEqual(projectTabCloseTargets(ids, 'b', 'all'), ['a', 'b', 'c', 'd']);
  assert.deepEqual(projectTabCloseTargets(ids, 'b', 'left'), ['a']);
  assert.deepEqual(projectTabCloseTargets(ids, 'b', 'right'), ['c', 'd']);
  assert.deepEqual(projectTabCloseTargets(ids, 'a', 'left'), []);
  assert.deepEqual(projectTabCloseTargets(ids, 'd', 'right'), []);
  assert.deepEqual(projectTabCloseTargets(ids, 'gone', 'others'), [], 'a tab closed meanwhile closes nothing');
});

test('the menu is wired to every project tab and closes through the save prompt', async () => {
  const main = await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
  assert.match(main, /onContextMenu=\{event => \{ event\.preventDefault\(\); event\.stopPropagation\(\); setTabMenu\(\{ id: project\.id/);
  for (const label of ['Close Tab', 'Close Other Tabs', 'Close All Tabs', 'Close Tabs to the Left', 'Close Tabs to the Right'])
    assert.ok(main.includes(`>${label}</button>`), label);
  assert.match(main, /className="task-tab-context workspace-tab-context" aria-label="Project tab commands"/);
  // Unsaved projects are queued for the Save / Don't save prompt; running ones stay open.
  assert.match(main, /requestCloseMany\(ids\) \{[\s\S]{0,700}!statuses\.current\.get\(id\)\?\.active[\s\S]{0,400}setPending\(current => current \?\? \{ ids: dirty, total: dirty\.length, exit: false \}\)/);
});
