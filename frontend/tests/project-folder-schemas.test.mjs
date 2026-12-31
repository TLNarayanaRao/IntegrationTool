import assert from 'node:assert/strict';
import fs from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const desktopSource = fs.readFileSync(new URL('../electron/main.cjs', import.meta.url), 'utf8');
const desktopAst = ts.createSourceFile('main.cjs', desktopSource, ts.ScriptTarget.Latest, true);
const first = desktopAst.statements.findIndex(node => node.declarationList?.declarations[0]?.name.getText() === 'safeProjectPart');
const last = desktopAst.statements.findIndex(node => node.expression?.arguments?.[0]?.text === 'mina:save-project-folder');
const handlers = new Map();
const desktop = vm.createContext({ fs, path, Buffer, structuredClone, ipcMain: { handle: (name, handler) => handlers.set(name, handler) } });
vm.runInContext(desktopAst.statements.slice(first, last + 1).map(node => node.getText()).join('\n'), desktop);
const readProjectFolder = vm.runInContext('readProjectFolder', desktop);
const writeProjectFolderContents = vm.runInContext('writeProjectFolderContents', desktop);
assert.ok(handlers.has('mina:save-project-folder'));
// The IPC handler adds sender checks and dialog-approved destinations; the
// folder writer receives the destination and the artifact allow-list.
const saveDesktop = async (_event, options, isAllowedArtifact = () => false) =>
  writeProjectFolderContents(options.path, options, isAllowedArtifact).folderPath;

const browserSource = fs.readFileSync(new URL('../src/main.tsx', import.meta.url), 'utf8');
const browserAst = ts.createSourceFile('main.tsx', browserSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
function findSave(node) {
  if (ts.isVariableDeclaration(node) && node.name.getText() === 'writeProjectFolder') return node.initializer;
  return ts.forEachChild(node, findSave);
}
const browserSave = ts.transpileModule(`const writeProjectFolder = ${findSave(browserAst).getText()};`,
  { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText;

// The folder writer loads this module on demand; the VM context cannot import, so it gets the module directly.
const projectFolderModule = await import('data:text/javascript;base64,' + Buffer.from(ts.transpileModule(fs.readFileSync(new URL('../src/projectFolder.ts', import.meta.url), 'utf8'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText).toString('base64'));

const { fileBytes, fileFolders } = await import('data:text/javascript;base64,' + Buffer.from(ts.transpileModule(fs.readFileSync(new URL('../src/resourceFiles.ts', import.meta.url), 'utf8'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText).toString('base64'));

async function saveBrowser(folder, project) {
  const directory = base => ({
    async getDirectoryHandle(name) {
      const next = path.join(base, name);
      await fs.promises.mkdir(next, { recursive: true });
      return directory(next);
    },
    async getFileHandle(name) {
      const next = path.join(base, name);
      return { createWritable: async () => ({ write: value => fs.promises.writeFile(next, value), close: async () => {} }) };
    },
  });
  const browserFolder = path.join(folder, 'Browser');
  await fs.promises.mkdir(browserFolder, {recursive: true});
  const context = vm.createContext({projectFolderModule, fileBytes, fileFolders, project, folder: directory(browserFolder), projectFilename: () => 'Browser', window: {}});
  await vm.runInContext(`${browserSave.replace('await import("./projectFolder")', 'projectFolderModule')}\nwriteProjectFolder(project, folder)`, context);
  return browserFolder;
}

test('desktop and browser project folders retain sample kind and stable mapping references', async t => {
  const folder = await fs.promises.mkdtemp(path.join(tmpdir(), 'mina-schema-folder-'));
  t.after(() => fs.promises.rm(folder, { recursive: true, force: true }));
  const sample = { id: 'imported-order-asset', name: 'Order.json', content: '{"type":"string"}',
    sample: true, package_path: 'Orders/Examples', source_path: 'contracts/data/Order.json' };
  const authored = { id: 'authored-asset', name: 'Entry.xsd', content: '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>',
    package_path: 'Orders/Models', source_path: 'contracts/Entry.xsd' };
  const snapshot = '{"type":"object","properties":{"type":{"type":"string"}},"x-mina-document-contract":true}';
  const task = { id: 'Task', package_path: 'Orders', activities: [
    { id: 'Parse', type: 'json', config: { schemaId: sample.id, schemaText: snapshot, inputMappings: {jsonString:'${input.body}'} } },
    { id: 'Compose', type: 'mapper', config: { sourceSchemaId: sample.id, sourceSchemaText: snapshot,
      targetSchemaId: authored.id, mappings: [{source:'${last.type}', target:'Order.type'}] } },
  ] };
  const project = { id: 'project', tasks: [task], resources: [], schemas: [sample, authored], properties: { local: [] }, packaging: {}, file_folders: ['Mine/Empty'],
    files: [{ folder: 'Files', name: 'a..b ü.bin', content: Buffer.from([0, 255, 13, 10]).toString('base64') }, { folder: 'Mine', name: 'empty.txt', content: '' }],
    test_suites: { 'Smoke tests': { cases: [{ name: 'one', task: 'Task' }] }, 'smoke/tests': { cases: [] } } };
  for (const saved of [await saveDesktop(null, { path: path.join(folder, 'Desktop'), project }), await saveBrowser(folder, project)]) {
    const reopened = JSON.parse(JSON.stringify(readProjectFolder(saved).project));
    assert.deepEqual(reopened.schemas, project.schemas);
    assert.deepEqual(reopened.tasks, project.tasks);
    assert.deepEqual(reopened.test_suites, project.test_suites);
    assert.deepEqual(reopened.files, project.files);
    assert.deepEqual(reopened.file_folders, project.file_folders);
    assert.deepEqual([...fs.readFileSync(path.join(saved, 'resources', 'Files', 'a..b ü.bin'))], [0, 255, 13, 10]);
    assert(fs.statSync(path.join(saved, 'resources', 'Mine', 'Empty')).isDirectory());
    assert.deepEqual(fs.readdirSync(path.join(saved, 'tests')).sort(), ['Smoke-tests.test.json', 'smoke-tests-2.test.json']);
  }
  const browser = path.join(folder, 'Browser');
  await fs.promises.unlink(path.join(browser, 'schemas', 'contracts', 'Entry.xsd.meta.json'));
  const legacy = readProjectFolder(browser).project.schemas.find(asset => asset.name === 'Entry.xsd');
  assert.equal(legacy.source_path, 'contracts/Entry.xsd');

  const sidecarCollision = { ...sample, id: 'actual-file', name: 'Order.json.meta.json', source_path: 'contracts/data/Order.json.meta.json' };
  const bad = { ...project, schemas: [sample, sidecarCollision] };
  await assert.rejects(saveDesktop(null, { path: path.join(folder, 'Collision'), project: bad }), /same folder file name/);
  await assert.rejects(saveBrowser(folder, bad), /same folder file name/);
});

test('package-local schema names and code files remain independent across folder saves', async t => {
  const root = await fs.promises.mkdtemp(path.join(tmpdir(), 'mina-roundtrip-'));
  t.after(() => fs.promises.rm(root, { recursive:true, force:true }));
  const schemas = ['Inbound', 'Outbound'].map(pkg => ({
    package_path:pkg, id:pkg, name:'Order.json', source_path:'', content:JSON.stringify({pkg})
  }));
  const project = {id:'test', tasks:[], resources:[], schemas, properties:{local:[]}, packaging:{}};
  const browser = await saveBrowser(root, project);
  assert.deepEqual(JSON.parse(JSON.stringify(readProjectFolder(browser).project.schemas)), schemas);
  assert(fs.statSync(path.join(browser, 'tests')).isDirectory(), 'a project without suites also has a tests folder');
  assert(fs.statSync(path.join(browser, 'resources', 'Files')).isDirectory(), 'and a Files folder');
  const activities = schemas.map(({id}) => {
    const source = path.join(root, id, 'helper.py');
    fs.mkdirSync(path.dirname(source));
    fs.writeFileSync(source, id);
    return {id, config:{artifactPath:source}};
  });
  project.tasks = [{id:'main', activities}];
  const folder = path.join(root, 'Desktop');
  // Artifacts outside the destination and the user's selections are not copied.
  const rejected = path.join(root, 'Rejected');
  const unapproved = writeProjectFolderContents(rejected, {project: structuredClone(project)}, () => false);
  assert.deepEqual([...unapproved.skippedArtifacts], ['helper.py', 'helper.py']);
  assert.equal(fs.existsSync(path.join(rejected, 'resources', 'code')), false);
  const realRoot = fs.realpathSync.native(root);
  const selected = candidate => schemas.some(({id}) => path.resolve(candidate).toLowerCase().startsWith(path.join(realRoot, id).toLowerCase() + path.sep));
  for (let pass=0; pass<2; pass++) {
    await saveDesktop(null, {path:folder, project}, selected);
    const loaded = readProjectFolder(folder).project;
    for (const a of loaded.tasks[0].activities) assert.equal(fs.readFileSync(a.config.artifactPath, 'utf8'), a.id);
    project.tasks = loaded.tasks;
    project.tasks[0].activities.reverse();
  }
  project.properties = {qa:[], QA:[]};
  await assert.rejects(saveDesktop(null, {path:folder, project}), /same folder file name/);
  await assert.rejects(saveBrowser(root, project), /same folder file name/);
});
