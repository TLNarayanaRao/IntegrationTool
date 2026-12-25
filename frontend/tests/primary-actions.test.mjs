import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const css=fs.readFileSync(new URL('../src/primary-actions.css',import.meta.url),'utf8');
const main=fs.readFileSync(new URL('../src/main.tsx',import.meta.url),'utf8');
const luminance=rgb=>{const [r,g,b]=rgb.map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4;});return .2126*r+.7152*g+.0722*b;};

test('white button text stays readable whatever accent a theme uses',()=>{
  const fills=[...css.matchAll(/var\(--accent2, var\(--accent\)\) (\d+)%, #04121f/g)].map(match=>+match[1]/100);
  assert.equal(fills.length,3);
  for(const share of fills){
    const lightest=[4,18,31].map(base=>255*share+base*(1-share));
    assert.ok(1.05/(luminance(lightest)+.05)>=4.5,'contrast for a white accent at '+share);
  }
});

test('the button rule loads after the theme styles',()=>{
  assert.ok(main.indexOf('./primary-actions.css')>main.indexOf('./studio-themes-2026.css'));
});

test('Arctic Light and Classic Office use the shared light styling',()=>{
  assert.match(main,/toggleAttribute\("data-seasonal-glass",[^;]*theme === "arctic" \|\| theme === "classic"\)/);
  for(const [file,theme] of [['themes.css','arctic'],['studio-ribbon.css','classic']])
    assert.match(fs.readFileSync(new URL('../src/'+file,import.meta.url),'utf8'),new RegExp('data-theme="'+theme+'"\\]\\{[^}]*--seasonal-canvas:'));
});

test('dialog bodies and Execution Analytics follow the theme',()=>{
  assert.match(css,/:where\(\.viewport-modal-layer\) :is\(main, aside\) \{ background: transparent; \}/);
  const analytics=fs.readFileSync(new URL('../src/execution-analytics.css',import.meta.url),'utf8');
  assert.match(analytics,/background: var\(--panel\);\s+color: var\(--text\)/);
  assert.doesNotMatch(analytics,/[^-]color: #/,'no fixed text colours');
});

test('disabled dialog buttons look disabled',()=>{
  assert.match(css,/:where\(\.viewport-modal-layer\) button:disabled \{ opacity: \.5; \}/);
});
