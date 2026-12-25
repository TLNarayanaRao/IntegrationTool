import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
const compiled = ts.transpileModule(await read('fullScreenPanel.ts'), { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { leavesFullScreen, readScroll, restoreScroll } = await import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));

const press = (over = {}) => ({ key: 'Escape', defaultPrevented: false, isComposing: false, target: { closest: () => null }, ...over });

test('Escape leaves full screen only when nothing else is using it', () => {
  assert.equal(leavesFullScreen(press(), true), true);
  assert.equal(leavesFullScreen(press({ target: null }), true), true);
  assert.equal(leavesFullScreen(press({ key: 'Enter' }), true), false);
  assert.equal(leavesFullScreen(press(), false), false, 'a dialog above it is open');
  assert.equal(leavesFullScreen(press({ defaultPrevented: true }), true), false, 'a completion list closed');
  assert.equal(leavesFullScreen(press({ isComposing: true }), true), false);
  assert.equal(leavesFullScreen(press({ target: { closest: () => ({}) } }), true), false, 'typing in a field or menu');
});

test('scroll positions survive moving the panel', () => {
  const row = { scrollTop: 0, scrollLeft: 0 }, tree = { scrollTop: 340, scrollLeft: 12 };
  const saved = readScroll({ querySelectorAll: () => [row, tree] });
  assert.equal(saved.length, 1);
  tree.scrollTop = tree.scrollLeft = 0;
  restoreScroll(saved);
  assert.deepEqual([tree.scrollTop, tree.scrollLeft], [340, 12]);
});

test('the panel is moved, not rebuilt, and uses the shared dialog layer', async () => {
  const dock = await read('ConfigDock.tsx');
  assert.equal(dock.match(/children\(button\)/g).length, 1);
  assert.match(dock, /createPortal\(children\(button\), host\)/);
  assert.match(dock, /<ModalLayer className="config-full-screen-layer">/);
  assert.match(await read('main.tsx'), /<ConfigDock>\{fullScreenButton => <section className="config"/);
});
