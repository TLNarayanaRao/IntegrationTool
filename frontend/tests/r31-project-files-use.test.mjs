// Where project files are found: search, delete and rename warnings, and the review.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createServer } from 'vite';

const vite = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
test.after(() => vite.close());
const files = await vite.ssrLoadModule('/src/resourceFiles.ts');
const search = await vite.ssrLoadModule('/src/projectSearch.ts');
const main = readFileSync(new URL('../src/main.tsx', import.meta.url), 'utf8');
const review = readFileSync(new URL('../src/projectReview.ts', import.meta.url), 'utf8');

const project = { id: 'p', name: 'P', active_environment: 'local', schemas: [],
  files: [{ folder: 'Files/Tls', name: 'ca.pem', content: 'eA==' }],
  properties: { local: [{ key: 'ca', value: 'project:/Files/Tls/ca.pem' }], qa: [{ key: 'ca', value: '/etc/ca.pem' }] },
  resources: [{ id: 'c', name: 'Api', config: { caFile: 'project:/Files/Tls/ca.pem' } }],
  tasks: [{ id: 't', name: 'T', kind: 'starter', activities: [{ id: 'a', name: 'Read', type: 'file', config: { path: 'project:/Files/Tls/ca.pem' } }],
    groups: [{ id: 'g', name: 'Each', config: { items: '${readLines("project:/Files/Tls/ca.pem")}' } }],
    transitions: [{ id: 'e', source: 'a', condition: { left: 'project:/Files/Tls/ca.pem' } }] }] };

test('a file used by a loop, a transition or a property is reported before it is deleted', () => {
  for (const [path, folder] of [['Files/Tls/ca.pem', false], ['Files/Tls', true]]) {
    const rows = files.pathReferences(project, path, folder);
    assert.deepEqual(rows.map(row => row.kind), ['Activity', 'Loop', 'Transition', 'Connection', 'Property']);
    assert.equal(new Set(rows.map(row => row.key)).size, rows.length);
    assert.deepEqual(rows.at(-1).location, { kind: 'property', environment: 'local', key: 'ca' });
  }
  assert.deepEqual(files.pathReferences(project, 'Files/Tls/ca.pe', false), []);
  const moved = files.movePath(project, 'Files/Tls', 'Files/Certificates', true);
  assert.equal(moved.properties.local[0].value, 'project:/Files/Certificates/ca.pem');
  assert.equal(files.pathReferences(moved, 'Files/Certificates/ca.pem', false).length, 5);
});

test('Project Search finds files by name and folder and opens them', () => {
  const rows = search.projectSearchIndex(project, {});
  assert.deepEqual(search.searchProject(rows, 'ca.pem', 'File').map(row => row.location), [{ kind: 'file', path: 'Files/Tls/ca.pem' }]);
  assert.equal(search.searchProject(rows, 'tls', '').length, 1);
  assert.ok(search.projectSearchKinds.includes('File'));
  assert.match(main, /location\.kind === "file"[\s\S]{0,260}setFilesDialog\(\{ kind: "open", file: location\.path \}\)/);
});

test('the review also reads property values and leaves the files of libraries to their library', () => {
  const rule = review.slice(review.indexOf('function missingFiles'), review.indexOf('function brokenTests'));
  assert.match(rule, /Object\.entries\(project\.properties\)/);
  assert.match(rule, /!value\.startsWith\("project:\/Libraries\/"\)/);
});

test('Expand and Collapse in the menu reach the same folders as the buttons', () => {
  assert.match(main, /label: "Expand Project Explorer"[^\n]+setExplorerFolders\(true\)/);
  assert.match(main, /label: "Collapse Project Explorer"[^\n]+setExplorerFolders\(false\)/);
});
