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
  // It sits in the first tab, so the settings start at the top of the panel.
  assert.match(await read('main.tsx'), /className="config-activity-name"[^\n]+activityIconAsset\(node, canvasDefinitions\)[^\n]+<span>\{builtInActivityLabel\(node, canvasDefinitions\)\}/);
  assert.doesNotMatch(editor, /activity-configuration-heading|builtInName/);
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

test('the location bar is gone and its height belongs to the canvas', async () => {
  const main = await read('main.tsx');
  assert.doesNotMatch(main, /studio-breadcrumb|Workspace location/);
  assert.match(await read('workspace-tabs.css'), /grid-template-rows:minmax\(28px,auto\) auto 0 minmax\(0,1fr\) minmax\(23px,auto\)!important/);
  assert.match(await read('workspace-themes.css'), /grid-template-rows: minmax\(28px,auto\) auto 0 minmax\(0,1fr\)/, 'Compact Workbench too');
});

test('the environment is chosen beside Commands, and production stays out of Studio runs', async () => {
  const main = await read('main.tsx');
  const bar = main.slice(main.indexOf('className="studio-commands-trigger"'), main.indexOf('className="menu-spacer"'));
  assert.match(bar, /<span>Commands<\/span><\/button>\s*<label className="menu-environment"[\s\S]+active_environment: name/);
  assert.match(bar, /disabled=\{!studioEnvironmentEnabled\(name\)\}/);
});

test('the settings panel can be hidden, and links into it bring it back', async () => {
  const main = await read('main.tsx');
  assert.match(main, /className="config-panel-toggle"/);
  assert.match(main, /configHidden && !executionPanelOpen \? "0px"/, 'execution results still show');
  for (const name of ['openSearchLocation', 'openInputMapping', 'openTransitionConfiguration', 'openFinding'])
    assert.match(main, new RegExp(`const ${name} = [^\\n]+\\n    setConfigHidden\\(false\\)`), name);
  // Hidden, not removed: unsaved text and undo history stay.
  assert.match(await read('config-dock.css'), /main\.config-hidden \.config-host \{ display:none; \}/);
});

test('canvas icons are 75% of their original size at 100% zoom', async () => {
  const css = await read('canvas-selection.css');
  assert.match(css, /\.node \.node-icon\{[^}]*flex:0 0 49\.5px;\s*width:49\.5px!important;\s*height:49\.5px!important;/);
  assert.match(await read('main.tsx'), /\[zoom, setZoom\] = useState\(1\)/);
});

test('the bars are only as tall as their text and grow with a larger font', async () => {
  const layout = await read('configuration-layout.css');
  assert.equal(layout.match(/grid-template-rows: minmax\(28px, auto\) minmax\(28px, auto\)/g).length, 2);
  const bars = await read('compact-bars.css');
  assert.doesNotMatch(bars.replace(/^.*svg \{.*$/gm, ''), /(^|[ ;{])height:\s*\d/m, 'no fixed heights except icons');
  assert.ok((await read('main.tsx')).indexOf('compact-bars.css') > (await read('main.tsx')).indexOf('configuration-layout.css'));
});

test('the running state and Stop share the task tabs row', async () => {
  const main = await read('main.tsx');
  const tabs = main.slice(main.indexOf('className="task-editor-tabs"'), main.indexOf('className="canvas-toolbar"'));
  assert.match(tabs, /\{executionActive && <div className="studio-execution-indicator">/);
  assert.equal(main.split('className="studio-execution-indicator"').length, 2);
  assert.doesNotMatch(await read('studio-ribbon.css'), /min-height:78px/);
});

test('the ribbon can be hidden from the View menu and stays hidden after a restart', async () => {
  const main = await read('main.tsx');
  assert.match(main, /ribbonHidden \? "Show Ribbon" : "Hide Ribbon"/);
  assert.match(main, /localStorage\.getItem\("mina-ribbon-hidden"\) === "1"/);
  assert.match(await read('compact-bars.css'), /\.ribbon-hidden > \.studio-ribbon:not\(\.debug-ribbon\) \{ display: none; \}/);
});

test('the Canvas bar keeps its task buttons together at the right', async () => {
  const main = await read('main.tsx');
  assert.match(main, /<PencilRuler aria-hidden="true"\/> Canvas\{entryMode/);
  assert.doesNotMatch(main, /Task Designer/);
  assert.doesNotMatch(main, /Starts when its configured event fires|Group selected/);
  assert.match(main, /onClick=\{createGroup\}[^>]*><Workflow\/> Loops<\/button>/);
  assert.match(await read('canvas-selection.css'), /\.canvas-toolbar > span:first-child \{ margin-right: auto;[^}]*\}/);
  assert.doesNotMatch(await read('groups.css'), /\.group-selected-button\{[^}]*margin-left:auto/);
});

test('the field search shares one thin row with the title and mapping buttons', async () => {
  const editor = await read('ActivityEditor.tsx');
  for (const title of ['Activity input', 'Target schema mapping']) {
    const start = editor.indexOf(`<SettingsTitle title="${title}"`), heading = editor.slice(start, editor.indexOf('</div>', start));
    assert.match(heading, /<InputTargetSearch[\s\S]+<MappingHistoryButtons/, title);
  }
  assert.equal(editor.split('<InputTargetSearch').length, 3, 'once in each editor');
});

test('every control shares one hover feel, taken from the theme', async () => {
  const feel = await read('control-feel.css');
  assert.match(await read('main.tsx'), /import "\.\/control-feel\.css";/);
  assert.match(feel, /--control-hover-bg: color-mix\(in srgb, var\(--accent\)/);
  assert.match(feel, /transition: background-color var\(--control-fade\)/);
  assert.match(feel, /prefers-reduced-motion: reduce/);
  for (const kept of ['.danger', '.primary', '.delete-selected-activity', '.debug-stop', '.note-color', '.canvas-content *']) assert.ok(feel.includes(kept), kept);
  // The keyboard focus ring is never replaced by the hover frame.
  assert.match(feel, /:focus-visible, \.canvas-content \*\) \{\s*outline: 1px solid/);
});
