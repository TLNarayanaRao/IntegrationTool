import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const code = ts.transpileModule(fs.readFileSync(new URL('../src/projectFolder.ts', import.meta.url), 'utf8'), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { readProjectFolder, testSuiteFiles } = await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));
const file = (path, value) => ({ webkitRelativePath: `Shop/${path}`, text: async () => JSON.stringify(value) });
const base = { id: 'shop', name: 'Shop', layout: { version: 1, tasks: ['tasks/a.json'], resources: [], schemas: [], properties: [], packaging: 'packaging/packaging.json' } };
const open = (descriptor, more = []) => readProjectFolder([file('project.json', descriptor), file('tasks/a.json', { id: 'a', activities: [] }), file('packaging/packaging.json', {}), ...more]);

test('every suite gets its own file in the tests folder', () => {
  const files = testSuiteFiles({ 'Smoke tests': { cases: [] }, 'smoke/tests': { cases: [1] }, 'Größe ✓': {}, '///': {} });
  assert.deepEqual(files.map(item => item.path), ['tests/Smoke-tests.test.json', 'tests/smoke-tests-2.test.json', 'tests/Größe.test.json', 'tests/suite.test.json']);
  assert.equal(files[1].content.name, 'smoke/tests', 'the real name is kept inside the file');
  assert.deepEqual(testSuiteFiles(), []);
});

test('a folder is read back with the suites it was written with', async () => {
  const suites = { 'Smoke tests': { cases: [{ name: 'one' }] }, 'smoke/tests': { cases: [] } }, files = testSuiteFiles(suites);
  const { project } = await open({ ...base, layout: { ...base.layout, tests: files.map(item => item.path) } }, files.map(item => file(item.path, item.content)));
  assert.deepEqual(project.test_suites, suites);
});

test('folders written by an older Studio keep the suites in project.json', async () => {
  assert.deepEqual((await open({ ...base, test_suites: { Old: { cases: [] } } })).project.test_suites, { Old: { cases: [] } });
  assert.equal('test_suites' in (await open(base)).project, false);
});

test('a missing suite file is named', async () => {
  await assert.rejects(open({ ...base, layout: { ...base.layout, tests: ['tests/gone.test.json'] } }), /Missing test suite: tests\/gone\.test\.json/);
});

test('every installed sample project keeps its suites on tasks that exist', () => {
  const folder = new URL('../public/samples/', import.meta.url);
  let suites = 0;
  for (const name of fs.readdirSync(folder).filter(item => item.endsWith('.json'))) {
    const project = JSON.parse(fs.readFileSync(new URL(name, folder), 'utf8'));
    if (!Array.isArray(project.tasks)) continue;
    const tasks = new Set(project.tasks.flatMap(task => [task.id, task.name]));
    for (const suite of Object.values(project.test_suites || {})) { suites++; for (const item of suite.cases) assert(tasks.has(item.task), `${name}: ${item.name}`); }
  }
  assert(suites >= 12, `${suites} suites`);
});
