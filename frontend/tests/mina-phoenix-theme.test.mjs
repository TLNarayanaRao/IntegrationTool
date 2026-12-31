import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import test from 'node:test';

const file = name => new URL(`../src/${name}`, import.meta.url);
const source = async name => (await readFile(file(name), 'utf8')).replaceAll('\r\n', '\n');
const css = (await source('phoenix-theme.css')).replace(/\/\*[\s\S]*?\*\//g, '');

const tokens = selector => {
  const start = css.indexOf(`\n${selector} {\n`);
  assert.ok(start >= 0, selector);
  const block = css.slice(start, css.indexOf('\n}', start));
  return Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[0-9a-f]{3,8});/gi)].map(match => [match[1], match[2]]));
};
const dark = tokens('body[data-theme="mina-phoenix"][data-plain-mode]');
const light = { ...dark, ...tokens('body[data-theme="mina-phoenix"][data-plain-mode="light"]') };

const luminance = hex => {
  const full = hex.length === 4 ? [...hex.slice(1)].map(c => c + c).join('') : hex.slice(1, 7);
  const [r, g, b] = [0, 2, 4].map(at => parseInt(full.slice(at, at + 2), 16) / 255)
    .map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a, b) => {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
};

test('MINA Phoenix keeps AA text in both modes', () => {
  for (const [mode, p] of Object.entries({ dark, light })) {
    for (const background of ['shell', 'panel', 'panel2', 'surface', 'seasonal-active', 'seasonal-hover']) {
      for (const tone of ['text', 'muted']) assert.ok(contrast(p[tone], p[background]) >= 4.5, `${mode} ${tone} on ${background}`);
    }
    for (const background of ['panel', 'panel2', 'surface']) assert.ok(contrast(p.accent, p[background]) >= 4.5, `${mode} accent on ${background}`);
    for (const [tone, background] of [['danger', 'error-bg'], ['success', 'success-bg'], ['warning', 'warning-bg']]) {
      assert.ok(contrast(p[`seasonal-${tone}`], p[`seasonal-${background}`]) >= 4.5, `${mode} ${tone}`);
    }
  }
});

test('MINA Phoenix is offered once, with light and dark, and survives disabled animated themes', async () => {
  const [options, main, backdrop] = await Promise.all(['themeOptions.ts', 'main.tsx', 'ThemeBackdrop.tsx'].map(source));
  assert.equal(options.match(/value: "mina-phoenix"/g).length, 1);
  assert.match(main, /theme === "plain-studio" \|\| theme === "mina-phoenix"\) &&/);
  assert.match(main, /enabled=\{themeMotion && animatedThemes\}/);
  assert.doesNotMatch(backdrop.slice(backdrop.indexOf('const scenes'), backdrop.indexOf('};')), /mina-phoenix/);
});

test('MINA Phoenix stays fast and stops for reduced motion', async () => {
  // Blurring live content behind panes dropped Studio to about 10 frames per second.
  assert.deepEqual([...css.matchAll(/backdrop-filter:\s*([^;}!]+)/g)].map(match => match[1].trim()).filter(value => value !== 'none'), []);
  const frames = css.match(/@keyframes phoenix-ember \{([\s\S]*?)\n\}/)[1];
  assert.deepEqual([...new Set([...frames.matchAll(/([\w-]+):/g)].map(match => match[1]))], ['transform']);
  const reduced = css.match(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/)[1];
  assert.match(reduced, /phoenix-scene > i \{ animation: none; \}/);
  assert.match(reduced, /phoenix-light \{ display: none; \}/);
  for (const [, asset] of css.matchAll(/url\(\.\/(assets\/phoenix\/[^)]+)\)/g)) assert.ok((await stat(file(asset))).size < 150_000, asset);
});

test('Transition colors chosen by the user are kept', async () => {
  assert.match(await source('main.tsx'), /customColor \|\| \([^;]*"var\(--wire, #5b7590\)"\)/);
  assert.doesNotMatch(css, /edge-line \{[^}]*stroke:/);
});
