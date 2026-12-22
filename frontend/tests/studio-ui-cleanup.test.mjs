// Studio chrome cleanup: no product label in the status bar, one activity heading
// (its own name), and the Data panel styled the same in every dialog that shows it.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');

test('the status bar starts with the project, not a product label', async () => {
  const main = await read('main.tsx');
  assert.doesNotMatch(main, /className="status-product"/);
  assert.match(main, /<footer className="studio-status-bar">\s*<span className="status-context">/);
});

test('the activity editor shows the activity name once', async () => {
  const editor = await read('ActivityEditor.tsx');
  assert.match(editor, /<SettingsTitle title=\{node\.name\} iconAsset=\{iconAsset\}\/>/);
  assert.doesNotMatch(editor, /<strong className="activity-display-name">\{node\.name\}<\/strong>/);
  assert.doesNotMatch(editor, /<SettingsTitle title=\{builtInName\} iconAsset=\{iconAsset\}\/>/);
  // Renaming still refuses a name another activity of the task already has.
  assert.match(editor, /An activity with this name already exists in this task\./);
});

test('transition condition and tracked fields share the Data panel styling', async () => {
  const condition = await read('TransitionConditionEditor.tsx');
  const tracked = await read('TrackedFieldsDialog.tsx');
  for (const source of [condition, tracked]) {
    assert.match(source, /import "\.\/dialog-data-pane\.css";/);
    assert.match(source, /dialog-data-pane/);
  }
  const css = await read('dialog-data-pane.css');
  assert.match(css, /\.dialog-data-pane :is\(\.source-tree-node, \.activity-source > button\)/);
  assert.doesNotMatch(css, /#[0-9a-f]{3,6}\b/i, 'theme variables only');
});
