import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

// DataCompose round 3: the mapping editor's pure path helpers on large (2,000+ field) schemas.
async function load(file) {
  const source = await readFile(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext}}).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
}
const {validateMapping} = await load('mappingValidation.ts');
const {mappingPathSuggestions} = await load('mappingCompletion.ts');

// The previous linear-scan rules, kept here as the reference behaviour.
function referenceFieldError(path, paths) {
  const root = path.split(/[.[]/)[0];
  if (['properties', 'vars', 'context', 'tasks'].includes(root)) return '';
  if (root === 'activities') {
    const activityRoot = path.split('.').slice(0, 3).join('.');
    const fields = paths.filter(candidate => candidate.startsWith(`${activityRoot}.`));
    return fields.length && !fields.some(candidate => candidate === path || candidate.startsWith(`${path}.`)) ? `Source field not found: ${path}.` : '';
  }
  const normalized = path.replace(/\[-?\d+\]/g, '').replace(/\.\d+(?=\.|$)/g, '');
  const candidates = paths.filter(candidate => candidate === root || candidate.startsWith(`${root}.`));
  if (!candidates.length) return `Unknown mapping source: ${root}.`;
  return candidates.length > 1 && !candidates.some(candidate => candidate === normalized || candidate.startsWith(`${normalized}.`)) ? `Source field not found: ${path}.` : '';
}

function referenceSuggestions(paths, prefix) {
  const token = prefix.match(/[\p{L}\p{N}_.@#%~\[\]-]+$/u)?.[0] || '';
  if (!token) return [];
  const candidates = new Set();
  for (const path of paths) {
    const parts = path.split('.');
    for (let count = 1; count <= parts.length; count++) candidates.add(parts.slice(0, count).join('.'));
  }
  return [...candidates].filter(path => path.toLowerCase().startsWith(token.toLowerCase()) && path !== token)
    .sort((a, b) => a.split('.').length - b.split('.').length || a.localeCompare(b)).slice(0, 30);
}

function seeded(seed) {
  return () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
}

test('indexed path validation gives the same answers as the linear scan', () => {
  const random = seeded(7);
  const names = ['input', 'last', 'activities', 'Order', 'Line', 'Straße', '#text', '@id', 'Q~urn%3Aa~Item', '注文', 'x', 'xy'];
  const pick = () => names[Math.floor(random() * names.length)];
  for (let round = 0; round < 300; round++) {
    const paths = [];
    for (let count = Math.floor(random() * 12); count >= 0; count--) {
      const depth = 1 + Math.floor(random() * 4);
      paths.push(Array.from({length: depth}, pick).join('.'));
    }
    for (let probe = 0; probe < 10; probe++) {
      const depth = 1 + Math.floor(random() * 4);
      let path = Array.from({length: depth}, pick).join('.');
      if (random() < .2) path += '[2]';
      const expected = referenceFieldError(path, paths);
      const actual = validateMapping(`\${${path}}`, 'string', paths);
      // A path the syntax check rejects never reaches the field lookup.
      if (/^Enter a valid source field path/.test(actual)) continue;
      assert.equal(actual, expected, `${path} in ${JSON.stringify(paths)}`);
    }
  }
});

test('suggestions keep their order and limit', () => {
  const random = seeded(11);
  const paths = Array.from({length: 400}, (_, index) => `input.g${Math.floor(random() * 9)}.f${index}.${random() < .5 ? 'Name' : 'name'}`);
  for (const prefix of ['${input.', '${input.g1', 'input.g2.f1', 'concat(${input.G', '${nothing', '']) {
    assert.deepEqual(mappingPathSuggestions(paths, prefix), referenceSuggestions(paths, prefix), prefix);
  }
});

test('validating every mapping of a 2,000-field schema stays linear', () => {
  // Was a scan of every known path per mapping: 2,000 fields took ~235 ms, 8,000 took ~3.8 s.
  const measure = count => {
    const paths = ['input', ...Array.from({length: count}, (_, index) => `input.group${index % 40}.field${index}`)];
    const started = performance.now();
    for (let index = 0; index < count; index++) {
      assert.equal(validateMapping(`concat(\${input.group${index % 40}.field${index}}, "x")`, 'string', paths), '');
    }
    return performance.now() - started;
  };
  measure(500);
  const small = Math.max(measure(1000), 1), large = measure(8000);
  // Eight times the fields: linear work is about 8x; the old quadratic work was about 64x.
  assert.ok(large / small < 30, `8x fields took ${(large / small).toFixed(1)}x as long`);
});
