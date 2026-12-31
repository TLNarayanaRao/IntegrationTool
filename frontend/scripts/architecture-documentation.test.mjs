import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { architectureDiagrams } from './architecture-diagrams.mjs';
import { grid, sequence, textWidth, wrap } from './diagram-renderer.mjs';

const root = new URL('../../', import.meta.url);
const read = name => fs.readFileSync(new URL(name, root), 'utf8').replace(/\r\n/g, '\n');
const guides = [...read('frontend/scripts/build-documentation.mjs').match(/const architectureGuides = \[([\s\S]*?)\];/)[1].matchAll(/'([^']+)'/g)].map(m => m[1]);

test('every architecture diagram is readable: no line through a box and no text over text', () => {
 assert.ok(architectureDiagrams.size >= 25);
 for (const [id, diagram] of architectureDiagrams) {
  assert.deepEqual(diagram.problems, [], id);
  assert.match(id, /^[a-z0-9-]+$/);
  assert.ok(diagram.title && diagram.alt.length > 40, `${id} needs a title and a description`);
  // Taller pictures would become unreadable on one PDF page.
  assert.ok(diagram.height <= 900, `${id} is ${diagram.height} high`);
  assert.doesNotMatch(diagram.svg, /<script|<foreignObject|\bon\w+=|href=|url\(/i, id);
  assert.doesNotMatch(diagram.svg, /NaN|undefined/, id);
 }
});

test('architecture guides show every diagram and only link to existing documents', () => {
 const shown = new Set();
 for (const file of guides) {
  const text = read(`docs/${file}`);
  assert.match(text, /^# .+\n/, file);
  assert.doesNotMatch(text.replace(/^```[\s\S]*?^```$/gm, ''), /^[ \t]+(?:[-*]|\d+\.) |^</m, `${file} uses Markdown that the documentation reader does not support`);
  for (const [, alt, id] of text.matchAll(/^!\[([^\]]*)\]\(diagram:([a-z0-9-]+)\)$/gm)) {
   assert.ok(alt, `${file}: ${id} has no description`);
   assert.ok(architectureDiagrams.has(id), `${file}: unknown diagram ${id}`);
   shown.add(id);
  }
  for (const [, target] of text.matchAll(/\]\(([A-Za-z0-9_./-]+\.md)\)/g)) assert.ok(fs.existsSync(new URL(`docs/${target}`, root)), `${file} links to missing ${target}`);
  // Each "##" heading becomes a tab.
  const tabs = [...text.matchAll(/^## (.+)$/gm)].map(m => m[1]);
  assert.equal(new Set(tabs).size, tabs.length, `${file} has two tabs with one name`);
 }
 assert.deepEqual([...architectureDiagrams.keys()].filter(id => !shown.has(id)), []);
});

test('the technology chapter states the versions the product really uses', () => {
 const manifest = JSON.parse(read('frontend/package.json'));
 const versions = new Map(Object.entries({ ...manifest.dependencies, ...manifest.devDependencies }));
 for (const name of ['administrator/requirements.txt', 'backend/requirements.txt'])
  for (const line of read(name).split('\n')) {
   const match = /^([\w.-]+)(?:\[[^\]]*\])?\s*([=<>!~][^;#]*)/.exec(line);
   if (match) versions.set(match[1].toLowerCase(), new Set([...(versions.get(match[1].toLowerCase()) || []), match[2].trim().replaceAll(',', ', ')]));
  }
 let checked = 0;
 for (const [, name, version] of read('docs/TECHNOLOGY_STACK.md').matchAll(/^\| `([^`]+)` \| ([^|]+) \|/gm)) {
  const real = versions.get(name) ?? versions.get(name.toLowerCase());
  assert.ok(real, `${name} is not a dependency any more`);
  assert.ok(real instanceof Set ? real.has(version.trim()) : real === version.trim(), `${name}: documented ${version.trim()}, used ${real instanceof Set ? [...real] : real}`);
  checked++;
 }
 assert.ok(checked > 40);
});

test('the renderer reports layout mistakes instead of hiding them', () => {
 const box = (id, at, title = id) => ({ id, at, title, tone: 'runtime' });
 const base = { id: 'x', title: 'X', alt: 'x', cols: 3 };
 const through = grid({ ...base, boxes: [box('a', [0, 0]), box('b', [1, 0]), box('c', [2, 0])], edges: [['a', 'c']] });
 assert.match(through.problems.join(), /a -> c crosses box b/);
 const covered = grid({ ...base, boxes: [box('a', [0, 0]), box('b', [1, 0])], edges: [['a', 'b', 'a much too long label for this gap']] });
 assert.match(covered.problems.join(), /covers box/);
 const zone = grid({ ...base, zones: [{ label: 'Z', tone: 'data', of: ['a', 'c'] }], boxes: [box('a', [0, 0]), box('b', [1, 0]), box('c', [2, 0])] });
 assert.match(zone.problems.join(), /zone "Z" covers box b/);
 assert.match(grid({ ...base, boxes: [box('a', [0, 0], 'W'.repeat(60))] }).problems.join(), /wider than box/);
 assert.throws(() => grid({ ...base, boxes: [box('a', [0, 0])], edges: [['a', 'missing']] }), /no box missing/);
 assert.throws(() => sequence({ ...base, people: [{ id: 'a', title: 'A', tone: 'data' }], steps: [['a', 'b', 'x']] }), /no participant b/);
});

test('diagram text is escaped and wrapped', () => {
 const drawing = grid({ id: 'x', title: '<b>&"', alt: '</desc><script>', cols: 1, boxes: [{ id: 'a', at: [0, 0], title: '<img>', tone: 'data' }] });
 assert.doesNotMatch(drawing.svg, /<script|<img|<b>/);
 for (const line of wrap('one two three four five six', 60, 12)) assert.ok(textWidth(line, 12) <= 60);
});
