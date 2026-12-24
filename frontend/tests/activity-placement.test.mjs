import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

async function load(file) {
  const source = await readFile(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
  return import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));
}
const { freeActivityPosition, pasteOffset, separateStackedActivities } = await load('activityPlacement.ts');
const { rewriteReferences } = await load('activitySnippets.ts');
const at = (x, y, id = '') => ({ id, position: { x, y } });

test('an activity added after a delete does not land on an existing one', () => {
  const nodes = [];
  for (let index = 0; index < 6; index++) nodes.push({ position: freeActivityPosition(nodes) });
  assert.deepEqual(nodes[4].position, { x: 160, y: 375 }, 'the usual rows of four are kept');
  nodes.splice(1, 1);
  const added = freeActivityPosition(nodes);
  assert.ok(nodes.every(item => Math.abs(item.position.x - added.x) >= 120 || Math.abs(item.position.y - added.y) >= 90));
});

test('pasting twice puts the second copy beside the first', () => {
  const original = [at(100, 100), at(280, 100)];
  assert.equal(pasteOffset(original, original), 34);
  assert.equal(pasteOffset(original, [...original, at(134, 134), at(314, 134)]), 68);
});

test('activities saved without a layout are spread out and a real layout is untouched', () => {
  const spread = separateStackedActivities([at(100, 100, 'a'), at(100, 100, 'b'), at(290, 100, 'c'), at(100, 100, 'd')]);
  assert.deepEqual(spread.map(item => [item.id, item.position.x]), [['a', 100], ['b', 480], ['c', 290], ['d', 670]]);
  const layout = [at(80, 150), at(270, 150)];
  assert.equal(separateStackedActivities(layout), layout);
});

test('references between activities follow a rename or copy in every form', () => {
  const ids = { Parse: 'Parse-Copy', Query: 'Query-Copy' };
  assert.deepEqual(rewriteReferences({ a: '${Parse.rows[0].id}', b: '${Parse[0]}', c: '${activities.Query.output.total}', d: '${Parse-2.id} ${Other.id}' }, ids),
    { a: '${Parse-Copy.rows[0].id}', b: '${Parse-Copy[0]}', c: '${activities.Query-Copy.output.total}', d: '${Parse-2.id} ${Other.id}' });
});

test('renaming and pasting update activities, transitions, groups and tracked fields', async () => {
  const main = await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
  assert.match(main, /config: rewriteReferences\(n\.config, ids\)/);
  assert.match(main, /config: rewriteReferences\(group\.config, ids\), member_activity_ids/);
  assert.match(main, /tracked_fields: rewriteReferences\(t\.tracked_fields, ids\)/);
  assert.match(main, /config: rewriteReferences\(structuredClone\(item\.config\), idMap\)/);
  assert.match(main, /condition: rewriteReferences\(item\.condition, idMap\)/);
  assert.match(main, /name: uniqueActivityName\(group\.name, usedGroupNames, "Group"\), config: rewriteReferences\(group\.config, idMap\)/);
});
