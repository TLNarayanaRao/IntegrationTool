import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const read = path => readFile(new URL(`../${path}`, import.meta.url), 'utf8');

test('Studio calls executable groups loops, in the editor, the picker and the project check', async () => {
  const main = await read('src/main.tsx');
  for (const text of ['Create loop', 'Edit loop', 'Save loop', 'Delete loop', 'Loop name', 'Loop type', 'Parent loop', 'Add to Loop…']) assert.ok(main.includes(text), text);
  assert.match(main, /groupCatalog\[groupType\]\.label\} Loop`/);
  assert.doesNotMatch(main, /(Create|Edit|Save|Delete|Parent|Continue after) group\b|Group (name|type|wiring|settings)\b|Add to Group|add\("error", "Group"/);
  assert.match(await read('src/ActivityPicker.tsx'), /label: "Loops", children: groupEntries/);
  assert.doesNotMatch(await read('src/groupDesigner.ts'), /\b(the|this|whole|every|child) group\b/);
});

test('renaming keeps the saved project format and the other kinds of group', async () => {
  const main = await read('src/main.tsx');
  assert.match(main, /parent_group_id/);
  assert.match(main, /member_activity_ids/);
  assert.match(main, /Default consumer group/);
  assert.match(main, /Logon group/);
  assert.match(main, /LDAP memberOf group DN/);
  assert.match(await read('src/ActivityEditor.tsx'), /For Each Group…/);
});
