import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';

const css = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');

test('workspace dialogs keep a single-column body whatever the stylesheet order', async () => {
  // `.runtime-modal main` (task-runtime.css) is a two-column grid with the same
  // specificity as `.workspace-modal > main`; in the production bundle it won,
  // pushing the Saved projects search box below the visible dialog.
  const text = await css('workspace-tabs.css');
  const rule = text.match(/([^{}]*\.runtime-modal\.workspace-modal\s*>\s*main[^{}]*)\{([^}]*)\}/);
  assert.ok(rule, 'a .runtime-modal.workspace-modal > main rule exists');
  assert.match(rule[2], /display:\s*block/);
});

test('short windows keep task canvas space above the configuration panel', async () => {
  const text = await css('configuration-layout.css');
  const rows = [...text.matchAll(/grid-template-rows:([^;]+);/g)].map(match => match[1]).filter(row => row.includes('--config-height'));
  assert.ok(rows.length >= 2);
  for (const row of rows) assert.match(row, /min\(var\(--config-height, 285px\), 65%, calc\(100% - \d+px\)\)/);
});

test('the test tabs of mapping activities do not keep the fixed rows of the designer', async () => {
  // `main{grid-template-rows:38px … 285px}` is for the designer. In these tabs it
  // left an empty band below the columns and overlapped the stacked cards.
  const text = await css('configuration-layout.css');
  for (const tab of ['transform-map-test', 'script_transform-test']) {
    const rule = [...text.matchAll(/([^{}]*)\{([^}]*)\}/g)].find(match => match[2].includes('grid-template-rows: none')
      && match[1].includes(`.${tab} > main`));
    assert.ok(rule, `${tab} resets the rows`);
  }
});

test('the menu bar scrolls at any width so Screen font and Theme stay reachable at large fonts', async () => {
  const text = await css('studio-ribbon.css');
  const rule = text.match(/(^|\n)\.app \.menu-bar \{([^}]*)\}/);
  assert.ok(rule, 'unconditional .app .menu-bar rule');
  assert.match(rule[2], /overflow-x:\s*auto/);
});

test('long project explorer labels are truncated instead of wrapping over the next row', async () => {
  const main = await readFile(new URL('../src/ResourceFolders.tsx', import.meta.url), 'utf8');
  assert.match(main, /<Download\/><span className="explorer-item-name">Import Integration Library<\/span>/);
});

test('the canvas toolbar cannot widen the workspace past a narrow window', async () => {
  // Its buttons need about 615px. The column grew with them and the right edge
  // of the tabs, canvas and configuration was cut off.
  const text = await css('canvas-selection.css');
  assert.match(text, /\.app > main \{ grid-template-columns: minmax\(0, 1fr\); \}/);
  assert.match(text, /\.app > main > \.canvas-toolbar \{ min-width: 0; overflow: auto hidden; \}/);
  // A normal scrollbar would take a third of these fixed-height bars.
  for (const [bar, source] of [['canvas-toolbar', text], ['menu-bar', await css('studio-ribbon.css')]])
    assert.match(source, new RegExp(`\\.${bar}::-webkit-scrollbar \\{ height: [45]px; \\}`), bar);
});
