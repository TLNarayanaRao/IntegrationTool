import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';

const read = path => readFile(new URL(path, import.meta.url), 'utf8');

test('menus are positioned with !important so the File menu stays below its own menu bar', async () => {
  // themes.css pins `.project-menu` at top:31px !important; with the workspace tab strip
  // the menu bar sits lower and the File menu used to cover it.
  const menu = await read('../src/StudioMenu.tsx');
  assert.match(menu, /setProperty\(property, value, "important"\)/);
  for (const property of ['left', 'top', 'bottom', 'max-height']) assert.match(menu, new RegExp(`set\\("${property}"`));
  assert.doesNotMatch(menu, /panel\.style\.(left|top|bottom|maxHeight)\s*=/);
});

test('saved project rows are themed and repeated names can be told apart', async () => {
  const [css, list] = [await read('../src/workspace-tabs.css'), await read('../src/SavedProjectList.tsx')];
  const rule = css.match(/\.saved-workspace-projects button \{([^}]*color:var\(--text\)[^}]*)\}/);
  assert.ok(rule, 'rows use theme colours instead of native light-grey buttons');
  assert.match(rule[1], /background:/);
  assert.match(rule[1], /border:1px solid var\(--line\)/);
  assert.match(css, /\.saved-workspace-projects button:focus-visible \{ outline:2px solid var\(--accent\)/);
  assert.match(list, /repeated\.has\(item\.name\) && <em className="saved-project-id">/);
  assert.match(list, /title=\{`\$\{item\.name\} \(\$\{item\.id\}\)`\}/);
});

test('disabled primary dialog actions look disabled in every theme', async () => {
  const css = await read('../src/studio-themes-2026.css');
  const rule = css.match(/\n\.runtime-modal footer \.primary:disabled \{([^}]*)\}/);
  assert.ok(rule);
  assert.match(rule[1], /opacity: \.5/);
  assert.match(rule[1], /cursor: not-allowed/);
});

test('Administrator console close buttons have accessible names', async () => {
  for (const path of ['../../administrator/web/index.html', '../../administrator/web/admin.js']) {
    const text = await read(path);
    const unnamed = [...text.matchAll(/<button\b[^>]*\bdata-close\b[^>]*>×<\/button>/g)].filter(match => !/aria-label=/.test(match[0]));
    assert.deepEqual(unnamed.map(match => match[0]), [], path);
  }
});
