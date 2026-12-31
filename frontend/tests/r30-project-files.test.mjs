// Resources > Files, folders beside Connections, and folder clicks that only select.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const vite = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
test.after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const files = await load('resourceFiles.ts');
const { folderClick, TreeBox } = await load('ExplorerTree.tsx');
const { default: ExplorerFiles } = await load('ExplorerFiles.tsx');
const { diffProjects } = await load('projectVersions.ts');
const { testConnection } = await load('connectionChecks.ts');
const { readProjectFolder } = await load('projectFolder.ts');
const main = readFileSync(new URL('../src/main.tsx', import.meta.url), 'utf8');

const item = (folder, name, text = 'x') => ({ folder, name, content: Buffer.from(text).toString('base64') });
const project = (more = {}) => ({ id: 'p', name: 'P', tasks: [], resources: [], ...more });
const plain = value => JSON.parse(JSON.stringify(value));

test('Files always exists, comes first, and folders above a file are listed', () => {
  assert.deepEqual(files.fileFolders({}), ['Files']);
  assert.deepEqual(files.fileFolders({ files: [item('Certificates/Test', 'a.pem')], file_folders: ['Archive'] }), ['Files', 'Archive', 'Certificates', 'Certificates/Test']);
});

test('names that Studio, Windows or the server refuse are refused here too', () => {
  const p = project({ files: [item('Files', 'a.txt')], file_folders: ['Files/Sub', 'Mine'] });
  for (const bad of ['Connections', 'libraries', 'code', 'NUL', 'a b', 'Files/a.b', 'mine', 'files', 'Files/sub']) assert.notEqual(files.folderProblem(p, bad), '', bad);
  for (const good of ['Templates', 'Files/Connections', 'Größe', 'Files/a_b-1']) assert.equal(files.folderProblem(p, good), '', good);
  assert.equal(files.folderProblem(p, 'MINE', 'Mine'), '', 'a rename may change only the case');
  for (const bad of ['', '..', 'a/b', 'a:b', 'con.txt', 'x.', ' x', 'A.TXT', 'Sub', 'a\ud800']) assert.notEqual(files.fileProblem(p, 'Files', bad), '', JSON.stringify(bad));
  for (const good of ['b.txt', 'Rechnung ü 🌹.pdf', 'no-extension', '.env.sample', 'a..b.txt']) assert.equal(files.fileProblem(p, 'Files', good), '', good);
});

test('the reserved folders and limits match the server', () => {
  const server = readFileSync(new URL('../../backend/app/project_files.py', import.meta.url), 'utf8');
  const reserved = [...server.match(/RESERVED_FOLDERS = \{([^}]+)\}/)[1].matchAll(/'([^']+)'/g)].map(match => match[1]);
  for (const name of reserved) assert.match(files.folderProblem({}, name), /folder of Studio/, name);
  assert.equal(files.folderProblem({}, 'other'), '');
  assert.equal(files.MAX_PROJECT_FILE_BYTES, 10 * 1024 * 1024);
  assert.equal(files.MAX_PROJECT_FILES, Number(server.match(/MAX_PROJECT_FILES = (\d+)/)[1]));
});

test('added files keep both copies, and Replace keeps the name', () => {
  const first = files.addFiles(project(), [item('Files', 'a.csv', 'one'), item('Files', 'A.csv', 'two')]).project;
  assert.deepEqual(first.files.map(file => file.name), ['a.csv', 'A-2.csv']);
  const second = files.addFiles(first, [item('Files', 'a.csv', 'three')], true).project;
  assert.equal(files.fileText(second.files[0]), 'three');
  assert.equal(second.files.length, 2);
  const large = files.addFiles(project(), [{ folder: 'Files', name: 'big', content: 'A'.repeat(14 * 1024 * 1024) }]);
  assert.match(large.error, /10\.0 MB/);
  assert.equal(large.project.files, undefined);
});

test('any bytes survive, and only real text opens in the editor', () => {
  const bytes = Uint8Array.from({ length: 70000 }, (_, index) => index % 256);
  const binary = { folder: 'Files', name: 'a.bin', content: files.base64Of(bytes) };
  assert.deepEqual(files.fileBytes(binary), bytes);
  assert.equal(files.fileSize(binary), 70000);
  assert.equal(files.fileText(binary), undefined);
  assert.equal(files.fileText(item('Files', 'a', '\ufeffGrüße 🌹')), '\ufeffGrüße 🌹');
});

const used = () => project({
  files: [item('Files', 'a.txt'), item('Files', 'a.txt.bak'), item('Files/Sub', 'b.txt')],
  tasks: [{ id: 't', name: 'T', activities: [
    { id: 'r', name: 'Read', type: 'file', config: { path: 'project:/Files/a.txt', other: "concat('project:/files/A.txt', 'x')" } },
    { id: 's', name: 'Other', type: 'file', config: { path: 'project:/Files/a.txt.bak' } },
    { id: 'u', name: 'Deep', type: 'file', config: { mappings: [{ source: 'project:/Files/Sub/b.txt' }] } }] }],
  resources: [{ id: 'c', name: 'Mail', type: 'smtp', config: { ca: 'project:/Files/Sub/b.txt' } }],
});

test('rename and move carry every setting along and touch no similar name', () => {
  const p = used(), renamed = files.movePath(p, 'Files/a.txt', 'Mine/c.txt', false);
  assert.equal(renamed.tasks[0].activities[0].config.path, 'project:/Mine/c.txt');
  assert.equal(renamed.tasks[0].activities[0].config.other, "concat('project:/Mine/c.txt', 'x')");
  assert.equal(renamed.tasks[0].activities[1], p.tasks[0].activities[1], 'a.txt.bak is another file');
  assert.deepEqual([renamed.files[0].folder, renamed.files[0].name], ['Mine', 'c.txt']);
  const folder = files.movePath(p, 'Files/Sub', 'Files/New', true);
  assert.equal(folder.tasks[0].activities[2].config.mappings[0].source, 'project:/Files/New/b.txt');
  assert.equal(folder.resources[0].config.ca, 'project:/Files/New/b.txt');
  assert.deepEqual(files.fileFolders(folder), ['Files', 'Files/New']);
});

test('deleting lists the settings that use the file or the folder', () => {
  const p = used(), names = (path, folder) => files.pathReferences(p, path, folder).map(entry => entry.name);
  assert.deepEqual(names('Files/a.txt', false), ['Read']);
  assert.deepEqual(names('Files/Sub', true), ['Deep', 'Mail']);
  const left = files.removePath(p, 'Files/Sub', true);
  assert.deepEqual(left.files.map(file => file.name), ['a.txt', 'a.txt.bak']);
  assert.deepEqual(files.fileFolders(left), ['Files']);
});

test('a file dragged out of a folder leaves the folder in place', () => {
  const next = files.movePath(project({ files: [item('Files/Sub', 'b.txt')] }), 'Files/Sub/b.txt', 'Files/b.txt', false);
  assert.deepEqual(files.fileFolders(next), ['Files', 'Files/Sub']);
});

test('a chosen folder keeps its subfolders with names the project accepts', async () => {
  const chosen = { size: 1, name: 'a.txt', webkitRelativePath: 'My Folder/v1.0/a.txt', arrayBuffer: async () => new Uint8Array([65]).buffer };
  const { files: read } = await files.readChosenFiles([chosen], 'Files');
  assert.deepEqual(plain(read), [{ folder: 'Files/My-Folder/v1-0', name: 'a.txt', content: 'QQ==' }]);
});

test('clicking a folder selects it; only its box opens or closes it', () => {
  const box = { getBoundingClientRect: () => ({ right: 20 }) }, calls = [];
  const click = folderClick(() => calls.push('select'), () => calls.push('toggle'));
  const at = (target, clientX, detail) => click({ currentTarget: { querySelector: () => box }, target, clientX, detail });
  at({}, 80, 1); at({}, 80, 2); at({}, 0, 0); // name, double click, Enter key
  assert.deepEqual(calls.splice(0), ['select', 'select', 'select']);
  at(box, 15, 1); at({}, 22, 1); at(box, 0, 0); // box, its edge, arrow keys
  assert.deepEqual(calls, ['toggle', 'toggle', 'toggle']);
  assert.match(renderToStaticMarkup(React.createElement(TreeBox, { open: true })), /tree-box open/);
});

test('no folder row opens or closes on a plain click', () => {
  for (const name of ['main.tsx', 'ResourceFolders.tsx', 'ProjectTests.tsx', 'ProjectPackages.tsx', 'ExplorerFiles.tsx']) {
    const source = readFileSync(new URL(`../src/${name}`, import.meta.url), 'utf8');
    const tree = name === 'main.tsx' ? source.slice(source.indexOf('className="explorer-application"'), source.indexOf('className="pane-splitter"')) : source;
    const rows = tree.split('aria-expanded=').slice(1);
    assert(rows.length, name);
    for (const part of rows) assert.match(part.slice(part.indexOf('onClick=')), /^onClick=\{folderClick\(/, `${name}: ${part.slice(0, 80)}`);
  }
});
test('New Package on Resources makes a folder under Resources, not under Connections', () => {
  assert.match(main, /menu\.type === "resources-root" && item\("New Package",[^\n]+actions\.newResourceFolder\)/);
  assert.match(main, /newResourceFolder: \(\) => setFilesDialog\(\{ kind: "folder", parent: "" \}\)/);
  assert.doesNotMatch(main, /\["tasks", "resources", "resources-root", "schemas"\]\.includes\(menu\.type\)/);
  const next = files.addFolder(project({ object_packages: { resources: ['Default'] } }), 'Mine');
  assert.deepEqual(next.file_folders, ['Mine']);
  assert.deepEqual(next.object_packages, { resources: ['Default'] });
});

const render = (props = {}) => renderToStaticMarkup(React.createElement(ExplorerFiles, { project: project({ files: [item('Files/Sub', 'b.txt')], file_folders: ['Mine'] }),
  readOnly: false, open: {}, toggle() {}, selected: '', select() {}, dialog: null, setDialog() {}, onChange() {}, onOpenReference() {}, onDownload() {}, notify() {}, ...props }));
test('the tree shows Files, nested folders and the filter result', () => {
  assert.match(render({ project: project() }), /data-file-folder="Files"/);
  const closed = render({ selected: 'files:Mine' });
  assert.match(closed, /tree-row active[^>]+data-file-folder="Mine"/);
  assert.doesNotMatch(closed, /b\.txt/);
  assert.match(render({ open: { 'files:Files': true, 'files:Files/Sub': true } }), /data-project-file="Files\/Sub\/b\.txt"/);
  const found = render({ matches: (...text) => text.includes('b.txt') });
  assert.match(found, /b\.txt/);
  assert.doesNotMatch(found, /Mine/);
});

test('a version comparison names the file and never shows its Base64', () => {
  const before = project({ files: [item('Files', 'a.txt', 'one')] }), after = project({ files: [item('Files', 'a.txt', 'two')] });
  const [change] = diffProjects(before, after);
  const text = JSON.stringify(change);
  assert.match(text, /Files\/a\.txt/);
  assert.doesNotMatch(text, new RegExp(after.files[0].content));
  assert.notDeepEqual(change.before, change.after);
  assert.deepEqual(diffProjects(before, structuredClone(before)), []);
});

test('Test Connection sends only the files its settings name', async () => {
  const sent = [], original = globalThis.fetch;
  globalThis.fetch = async (_url, options) => { sent.push(JSON.parse(options.body)); return { ok: true, json: async () => ({ ok: true }) }; };
  try {
    const all = [item('Files', 'ca.pem'), item('Files', 'secret.txt')];
    await testConnection({ id: 'c', name: 'C', type: 'http', config: { ca: 'project:/files/CA.pem' } }, new AbortController().signal, all);
    await testConnection({ id: 'c', name: 'C', type: 'http', config: { host: 'h' } }, new AbortController().signal, all);
  } finally { globalThis.fetch = original; }
  assert.deepEqual(sent.map(body => body.project_files.map(file => file.name)), [['ca.pem'], []]);
});

test('a project folder opened in the browser brings its files along and refuses odd paths', async () => {
  const entry = (path, value) => ({ webkitRelativePath: `Shop/${path}`, text: async () => String(value), arrayBuffer: async () => new Uint8Array(Buffer.from(value)).buffer });
  const open = layout => readProjectFolder([entry('project.json', JSON.stringify({ id: 's', file_folders: ['Mine'], layout: { version: 1, ...layout } })), entry('resources/Files/Sub/a..b.bin', '\u0000ä')]);
  const { project: opened } = await open({ files: ['resources/Files/Sub/a..b.bin'] });
  assert.deepEqual(plain(opened.files), [{ folder: 'Files/Sub', name: 'a..b.bin', content: Buffer.from('\u0000ä').toString('base64') }]);
  assert.deepEqual(opened.file_folders, ['Mine']);
  for (const bad of ['resources/../x', 'resources/x', 'tasks/Files/x', 5]) await assert.rejects(open({ files: [bad] }), /Invalid file path/);
  await assert.rejects(open({ files: ['resources/Files/gone'] }), /Missing file/);
});

test('MINA Review names project files that are gone, and only those', async () => {
  const { reviewProject } = await load('projectReview.ts');
  const step = (id, path) => ({ id, name: id, type: 'file', config: { path } });
  const p = project({ active_environment: 'local', schemas: [], properties: { local: [] }, files: [item('Files', 'a.txt')],
    tasks: [{ id: 't', name: 'T', kind: 'starter', groups: [], transitions: [], activities: [step('Good', 'project:/files/A.txt'), step('Bad', 'project:/Files/gone.txt'), step('Dynamic', 'project:/Files/${input.x}')] }],
    resources: [{ id: 'c', name: 'Mail', type: 'smtp', config: { ca: 'project:/Files/ca.pem' } }] });
  const rules = { validate: () => [], activityFields: () => [], missingFields: () => [], connectionFields: () => [] };
  const found = reviewProject(p, rules).findings.filter(entry => entry.title === 'Project files that do not exist');
  assert.deepEqual(found.map(entry => entry.where.split(' / ').pop()), ['Bad', 'Mail']);
});
