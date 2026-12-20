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

test('the menu bar scrolls at any width so Screen font and Theme stay reachable at large fonts', async () => {
  const text = await css('studio-ribbon.css');
  const rule = text.match(/(^|\n)\.app \.menu-bar \{([^}]*)\}/);
  assert.ok(rule, 'unconditional .app .menu-bar rule');
  assert.match(rule[2], /overflow-x:\s*auto/);
});

test('long project explorer labels are truncated instead of wrapping over the next row', async () => {
  const main = await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
  assert.match(main, /<Download\/><span className="explorer-item-name">Import Integration Library<\/span>/);
});
