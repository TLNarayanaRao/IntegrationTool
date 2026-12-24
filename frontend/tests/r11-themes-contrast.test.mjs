import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';

const source = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');

const staticThemes = ['plain-porcelain', 'obsidian', 'legible-dusk'];
const dynamicThemes = ['signal-traces', 'zen-ripples', 'desert-wind'];
const newThemes = [...staticThemes, ...dynamicThemes];
// Brightest colour each animated backdrop paints, which shows through the translucent glass.
const backdropPeaks = {'signal-traces': '#0f3a52', 'zen-ripples': '#2a4a4f', 'desert-wind': '#7a3f2c'};

function hex(value) {
  const match = /^#([0-9a-f]{6})(?:[0-9a-f]{2})?$/i.exec(value.trim());
  assert.ok(match, `expected an opaque #rrggbb colour, got ${value}`);
  return [0, 2, 4].map(index => parseInt(match[1].slice(index, index + 2), 16));
}
function luminance(rgb) {
  const [r, g, b] = rgb.map(channel => {
    const c = channel / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a, b) {
  const [x, y] = [luminance(typeof a === 'string' ? hex(a) : a), luminance(typeof b === 'string' ? hex(b) : b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}
const blend = (front, back, backShare) => hex(front).map((channel, index) => Math.round(channel * (1 - backShare) + hex(back)[index] * backShare));

async function palettes() {
  const css = await source('studio-themes-2026.css');
  const result = {};
  for (const block of css.matchAll(/([^{}]+)\{([^{}]*--text:[^{}]*)\}/g)) {
    const name = /data-theme="([^"]+)"/.exec(block[1])?.[1];
    if (!name) continue;
    result[name] = Object.fromEntries([...block[2].matchAll(/--([\w-]+):\s*([^;]+);/g)].map(match => [match[1], match[2].trim()]));
  }
  return result;
}

test('every 2026 theme has a palette, a picker entry and the stylesheet is imported', async () => {
  const [themes, main, options] = [await palettes(), await source('main.tsx'), await source('themeOptions.ts')];
  assert.match(main, /import "\.\/studio-themes-2026\.css";/);
  for (const name of newThemes) {
    assert.ok(themes[name], `${name} palette block`);
    assert.match(options, new RegExp(`\\{ value: "${name}", label: "[^"]+", detail: "[^"]+" \\}`), `${name} picker entry`);
  }
});

test('2026 palettes meet WCAG AA for text, controls and focus', async () => {
  const themes = await palettes();
  for (const name of newThemes) {
    const p = themes[name];
    const surfaces = [p.shell, p.panel, p.panel2, p.surface, p.field].filter(Boolean);
    const bodyMinimum = name === 'legible-dusk' ? 7 : 4.5;
    for (const background of surfaces) {
      assert.ok(contrast(p.text, background) >= bodyMinimum, `${name} text on ${background}: ${contrast(p.text, background).toFixed(2)}`);
      assert.ok(contrast(p.muted, background) >= bodyMinimum, `${name} muted on ${background}: ${contrast(p.muted, background).toFixed(2)}`);
      assert.ok(contrast(p.accent, background) >= 4.5, `${name} accent on ${background}: ${contrast(p.accent, background).toFixed(2)}`);
      assert.ok(contrast(p.accent2, background) >= 4.5, `${name} accent2 on ${background}: ${contrast(p.accent2, background).toFixed(2)}`);
      assert.ok(contrast(p.focus, background) >= 3, `${name} focus ring on ${background}`);
    }
    if (p['r11-primary']) {
      assert.ok(contrast(p['r11-on-primary'], p['r11-primary']) >= 4.5, `${name} primary button label`);
      for (const tone of ['r11-danger', 'r11-warning']) {
        for (const background of surfaces) assert.ok(contrast(p[tone], background) >= 4.5, `${name} ${tone} on ${background}`);
      }
    }
    if (name === 'legible-dusk') {
      // Control boundaries must be visible (WCAG 1.4.11) in the high-legibility theme.
      for (const background of surfaces) assert.ok(contrast(p.line, background) >= 3, `legible-dusk line on ${background}`);
    }
  }
});

test('Porcelain keeps plain status colours and primary buttons legible', async () => {
  const p = (await palettes())['plain-porcelain'];
  assert.ok(contrast('#ffffff', p['plain-primary-bg']) >= 4.5);
  assert.ok(contrast('#ffffff', p['plain-danger-bg']) >= 4.5);
  for (const tone of ['info', 'success', 'warning', 'error']) {
    const ratio = contrast(p[`plain-${tone}-text`], p[`plain-${tone}-bg`]);
    assert.ok(ratio >= 4.5, `${tone}: ${ratio.toFixed(2)}`);
  }
  assert.ok(contrast(p.text, p.selection) >= 4.5, 'selected rows');
  assert.equal(p['plain-scheme'], 'light');
});

test('dynamic 2026 themes keep AA text over the glass and the visible backdrop', async () => {
  const themes = await palettes();
  for (const name of dynamicThemes) {
    const p = themes[name];
    // Panels are at least 84% opaque glass; the canvas is 72% opaque.
    const glass = [blend(p.panel, backdropPeaks[name], 0.16), blend(p.surface, backdropPeaks[name], 0.28)];
    for (const background of glass) {
      assert.ok(contrast(hex(p.text), background) >= 4.5, `${name} text on glass`);
      assert.ok(contrast(hex(p.muted), background) >= 4.5, `${name} muted on glass`);
    }
  }
});

test('dynamic 2026 scenes are registered, GPU-friendly and stop for reduced motion', async () => {
  const [css, backdrop] = [await source('studio-themes-2026.css'), await source('ThemeBackdrop.tsx')];
  for (const name of dynamicThemes) {
    assert.match(backdrop, new RegExp(`"${name}": \\{ count: \\d+`), `${name} scene`);
    assert.match(css, new RegExp(`\\.ambient-${name}\\b`), `${name} backdrop styles`);
  }
  for (const frames of css.matchAll(/@keyframes [\w-]+\s*\{([\s\S]*?)\n\}/g)) {
    const properties = [...frames[1].matchAll(/([\w-]+)\s*:/g)].map(match => match[1]);
    assert.deepEqual([...new Set(properties)].filter(property => !['transform', 'opacity'].includes(property)), [], frames[0].slice(0, 40));
  }
  const reduced = css.match(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/);
  assert.ok(reduced, 'reduced-motion block');
  assert.match(reduced[1], /\.ambient-backdrop > i::after \{ animation: none !important; \}/);
  assert.match(css, /data-playback="paused"\] \.ambient-backdrop > i::after \{ animation-play-state: paused; \}/);
});
