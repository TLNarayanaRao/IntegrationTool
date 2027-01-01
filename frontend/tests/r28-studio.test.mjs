import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { createRequire } from 'node:module';
import ts from 'typescript';

const source = name => fs.readFileSync(new URL(`../src/${name}`, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
const require = createRequire(import.meta.url);

/** Compile one component and render it to HTML; imports in `replace` are supplied by the test. */
function component(name, replace = {}) {
  const code = ts.transpileModule(source(name), { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText;
  const module = { exports: {} };
  new Function('require', 'module', 'exports', code)(id => id in replace ? replace[id] : id.endsWith('.css') ? {} : require(id), module, module.exports);
  return module.exports;
}
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const icon = () => null;

test('a greyed-out menu command says why it is not available', () => {
  const { MenuCommands } = component('StudioMenu.tsx', { './menuColumns': { menuColumns: commands => [commands] } });
  const html = renderToStaticMarkup(React.createElement(MenuCommands, { dismiss() {}, commands: [
    { label: 'Run Task', detail: 'Choose a task', icon, action() {}, disabled: 'Stop the current run or debug session first' },
    { label: 'Undo', detail: 'Restore', icon, action() {}, disabled: false },
    { label: 'Old', detail: 'Plain', icon, action() {}, disabled: true },
  ] }));
  assert.match(html, /<button type="button" disabled="" title="Choose a task"><span><b>Run Task<\/b><small>Stop the current run or debug session first<\/small>/);
  assert.match(html, /<button type="button"><span><b>Undo<\/b><small>Restore<\/small>/);
  assert.match(html, /<button type="button" disabled=""><span><b>Old<\/b><small>Plain<\/small>/);
});

test('Studio Commands shows the same reason', () => {
  const { default: StudioCommands } = component('StudioCommands.tsx', { './ModalLayer': { __esModule: true, default: ({ children }) => children } });
  globalThis.document ??= { activeElement: null };
  globalThis.HTMLElement ??= class {};
  const html = renderToStaticMarkup(React.createElement(StudioCommands, { onClose() {}, groups: [{ label: 'Run', commands: [
    { label: 'Continue', detail: 'Resume', icon, action() {}, disabled: 'No debug session is paused' }] }] }));
  assert.match(html, /No debug session is paused/);
  assert.match(html, /aria-disabled="true"/);
  assert.match(html, /Unavailable/);
});

test('every menu command that can be greyed out has a reason', () => {
  const main = source('main.tsx');
  const commands = main.slice(main.indexOf('const editCommands: StudioCommand[]'), main.indexOf('const toolCommands: StudioCommand[]'));
  const conditions = [...commands.matchAll(/label: ("[^"]+"|[^,]+),[^\n]*?(?:\n\s+[^\n{]*?)?disabled: ([^\n]+?) \}/g)];
  assert.ok(conditions.length > 20);
  for (const [, label, condition] of conditions) {
    // These two say it in their description, or are never shown without a project.
    if (/Reopen Closed Task Tab|"Attention"/.test(label)) continue;
    assert.match(condition, /whileRunning|noTask|notEditable|&& "[A-Z]/, label);
    assert.doesNotMatch(condition, /(^|\|\| )!?(executionActive|editorOpen)( |$)(?!&&)/, label);
  }
});

test('the help link of every activity opens its own page', () => {
  const { activityTopic } = component('ActivityDocumentationTab.tsx', { './FunctionHelpDialog': {}, './mapper-functions': {}, './activityDocumentation': {} });
  const pages = new Set(JSON.parse(fs.readFileSync(new URL('../public/help/documentation-data.json', import.meta.url), 'utf8')).pages.map(page => page.id));
  const catalog = JSON.parse(fs.readFileSync(new URL('../../backend/app/ai_activity_catalog.json', import.meta.url), 'utf8'));
  const missing = catalog.map(item => activityTopic({ type: item.type, config: { operation: item.operation } })).filter(id => !pages.has(id));
  assert.deepEqual(missing, []);
  // Saved without an operation, and the JBoss MQ activities that run as JMS.
  for (const type of ['start', 'end', 'catch', 'timer', 'call_task', 'http_response']) assert.ok(pages.has(activityTopic({ type })), type);
  assert.equal(activityTopic({ type: 'jms', config: { operation: 'send_message', variant: 'jboss' } }), 'activity-jboss-send-message');
  assert.ok(pages.has('activity-jboss-send-message'));
});
test('only the open configuration tab is underlined, not the heading before the tabs', () => {
  const css = source('studio-shell.css');
  assert.match(css, /\.config \.tabs b\{border-bottom-color:transparent\}/);
  assert.match(css, /\.config \.tabs button\.active\{border-bottom-color:var\(--accent/);
  assert.match(source('main.tsx'), /aria-current=\{!executionPanelOpen && visibleActivityTab === tab \? "true" : undefined\}/);
});

test('activity icons have no picture background of their own', () => {
  // Each of these once had a white checkerboard painted into the picture.
  for (const name of ['ftp-change-dir.png', 'file-tools.png', 'sftp.png']) {
    const bytes = fs.readFileSync(new URL(`../public/activity-icons/${name}`, import.meta.url));
    assert.equal(bytes.toString('latin1', 1, 4), 'PNG', name);
    assert.equal(bytes[25], 6, `${name} has no transparency`);
  }
  assert.doesNotMatch(source('studio-shell.css'), /file-tools\.png/);
});