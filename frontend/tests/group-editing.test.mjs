import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

async function load(file) {
  const source = await readFile(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
  return import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));
}

const { deleteGroup, groupsWithinSelection, pasteGroups, pruneGroupMembers } = await load('groupEditing.ts');
const { describeGroupWiring } = await load('groupDesigner.ts');

const nest = [
  { id: 'outer', name: 'Outer', member_activity_ids: ['a'] },
  { id: 'middle', name: 'Middle', parent_group_id: 'outer', member_activity_ids: ['b'] },
  { id: 'inner', name: 'Inner', parent_group_id: 'middle', member_activity_ids: ['c'] },
];

test('deleting activities removes them from groups and drops groups left empty', () => {
  const pruned = pruneGroupMembers(nest, new Set(['c']));
  assert.deepEqual(pruned.map(group => group.id), ['outer', 'middle']);
  assert.deepEqual(pruneGroupMembers(nest, new Set(['b'])).find(group => group.id === 'middle').member_activity_ids, [],
    'a group that still has a child group stays');
  assert.deepEqual(pruneGroupMembers(nest, new Set(['a', 'b', 'c'])), []);
});

test('deleting a nested group keeps its children inside the enclosing group', () => {
  const remaining = deleteGroup(nest, 'middle');
  assert.equal(remaining.find(group => group.id === 'inner').parent_group_id, 'outer');
  assert.equal(deleteGroup(nest, 'outer').find(group => group.id === 'middle').parent_group_id, null);
});

test('copy keeps groups whose activities are all selected and paste remaps them', () => {
  assert.deepEqual(groupsWithinSelection(nest, new Set(['b', 'c'])).map(group => group.id), ['middle', 'inner']);
  assert.deepEqual(groupsWithinSelection(nest, new Set(['c'])).map(group => group.id), ['inner']);
  const copied = groupsWithinSelection(nest, new Set(['b', 'c']));
  const pasted = pasteGroups(copied, { b: 'b2', c: 'c2' }, (_group, index) => `copy-${index}`);
  assert.deepEqual(pasted.map(({ id, parent_group_id, member_activity_ids }) => ({ id, parent_group_id, member_activity_ids })), [
    { id: 'copy-0', parent_group_id: null, member_activity_ids: ['b2'] },
    { id: 'copy-1', parent_group_id: 'copy-0', member_activity_ids: ['c2'] },
  ]);
});

test('a member error transition or a conditional break is not a second group exit', () => {
  const members = new Set(['a', 'b']);
  const edges = [
    { source: 'start', target: 'a' }, { source: 'a', target: 'b' }, { source: 'b', target: 'after' },
  ];
  assert.deepEqual(describeGroupWiring('for_each', members, edges).issues, []);
  assert.deepEqual(describeGroupWiring('for_each', members, [...edges, { source: 'a', target: 'handler', type: 'error' }]).issues, []);
  assert.deepEqual(describeGroupWiring('for_each', members, [...edges, { source: 'a', target: 'end', type: 'success_condition' }]).issues, []);
  assert.match(describeGroupWiring('for_each', members, [...edges, { source: 'a', target: 'end' }]).issues.join(), /single exit/);
});
