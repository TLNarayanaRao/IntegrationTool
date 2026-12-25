// Studio chrome cleanup: no product label in the status bar, the built-in activity name as
// the heading with the user's name in Display name, and the Data panel styled the same in every dialog that shows it.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');

test('the status bar starts with the project, not a product label', async () => {
  const main = await read('main.tsx');
  assert.doesNotMatch(main, /className="status-product"/);
  assert.match(main, /<footer className="studio-status-bar">\s*<span className="status-context">/);
});

test('the activity heading is the built-in name and the user name is only in Display name', async () => {
  const editor = await read('ActivityEditor.tsx');
  assert.match(editor, /<SettingsTitle title=\{builtInName\} iconAsset=\{iconAsset\}\/>/);
  assert.doesNotMatch(editor, /<strong className="activity-display-name">\{node\.name\}<\/strong>/);
  assert.doesNotMatch(editor, /<SettingsTitle title=\{node\.name\}/);
  assert.match(editor, /\n\s*\{nameField\}\r?\n/, 'every activity has the Display name field');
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

test('the breadcrumb bar is thin and grows only with larger text', async () => {
  const css = await read('workspace-tabs.css');
  assert.match(css, /grid-template-rows:30px auto minmax\(26px,auto\) minmax\(0,1fr\) 25px!important/);
  assert.match(await read('workspace-themes.css'), /grid-template-rows: 30px 58px minmax\(26px,auto\)/, 'Compact Workbench too');
  assert.match(css, /> header \.environment select \{ height:auto!important; min-height:0!important/);
});

test('canvas icons are 75% of their original size at 100% zoom', async () => {
  const css = await read('canvas-selection.css');
  assert.match(css, /\.node \.node-icon\{[^}]*flex:0 0 49\.5px;\s*width:49\.5px!important;\s*height:49\.5px!important;/);
  assert.match(await read('main.tsx'), /\[zoom, setZoom\] = useState\(1\)/);
});

test('the Task Designer bar keeps its task buttons together at the right', async () => {
  const main = await read('main.tsx');
  assert.doesNotMatch(main, /Starts when its configured event fires|Group selected/);
  assert.match(main, /onClick=\{createGroup\}[^>]*><Workflow\/> Loops<\/button>/);
  assert.match(await read('canvas-selection.css'), /\.canvas-toolbar > span:first-child \{ margin-right: auto;[^}]*\}/);
  assert.doesNotMatch(await read('groups.css'), /\.group-selected-button\{[^}]*margin-left:auto/);
});
