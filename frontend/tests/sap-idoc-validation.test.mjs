import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
import { createServer } from 'vite';
import { propertyNamesSource } from "./property-names-source.mjs";
import { entrySource } from './starter-source.mjs';

const vite = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
const helpers = Object.assign({}, ...await Promise.all(['canvasWires.ts', 'taskCalls.ts', 'httpRoutes.ts', 'idocParser.ts', 'TimerSchedule.tsx'].map(name => vite.ssrLoadModule(`/src/${name}`))));
test.after(() => vite.close());
Object.assign(globalThis, helpers); // the validators below import these

// Exercise the actual Task and Project validators without mounting the Studio.
const source = await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
const ast = ts.createSourceFile('main.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const setupSource = await readFile(new URL('../src/executionSetup.ts', import.meta.url), 'utf8');
const namingSource = await readFile(new URL('../src/studioObjectName.ts', import.meta.url), 'utf8');
const sharedVariableSource = await readFile(new URL('../src/sharedVariableResources.ts', import.meta.url), 'utf8');
const securitySource = await readFile(new URL('../src/securityActivities.ts', import.meta.url), 'utf8');
const packageSource = await readFile(new URL('../src/ProjectPackages.tsx', import.meta.url), 'utf8');
const packageAst = ts.createSourceFile('packages.tsx', packageSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const packageNames = new Set(['DEFAULT_PACKAGE','packagePattern','packagePath']);
const packageHelpers = packageAst.statements.filter(statement => packageNames.has(statement.name?.getText(packageAst)) ||
  statement.declarationList?.declarations.some(declaration => packageNames.has(declaration.name.getText(packageAst))));
const names = new Set(['isTaskTerminal', 'propertyBindingKey', 'validateTaskDefinition', 'validateProjectDefinition']);
const declarations = ast.statements.filter(statement => ts.isVariableStatement(statement)
  && statement.declarationList.declarations.some(declaration => names.has(declaration.name.getText(ast))));
assert.equal(declarations.length, names.size);
const compiled = ts.transpileModule([entrySource, propertyNamesSource, setupSource.replace(/^import[^\n]+\n/gm, ''), namingSource, sharedVariableSource, securitySource,
  ...packageHelpers.map(statement => statement.getText(packageAst)),
  'const activityMappingIssues = () => [];', 'const activityInstallIssue = () => null;', ...declarations.map(statement => statement.getText(ast))].join('\n')
  + '\nexport { validateTaskDefinition, validateProjectDefinition };',
  { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { validateTaskDefinition, validateProjectDefinition } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

function fixture(connectionConfig = {}) {
  const activity = (id, operation) => ({ id, name: id, type: 'sap', config: { operation, resourceId: 'sap', inputMappings: {} } });
  const task = { id: 'task', name: 'Receive IDoc', kind: 'starter', groups: [],
    activities: [activity('listener', 'idoc_listener'), activity('parser', 'idoc_parser'), { id: 'end', name: 'End', type: 'end', config: {} }],
    transitions: [{ source: 'listener', target: 'parser' }, { source: 'parser', target: 'end' }] };
  return { name: 'IDoc app', tasks: [task], resources: [{ id: 'sap', name: 'SAP', type: 'sap', config: connectionConfig }], schemas: [],
    properties: { local: [] }, packaging: { artifact_name: 'idoc', version: '1.0.0' } };
}

test('task validation resolves connection selection using the requested profile', () => {
  const project = fixture({idocType: 'ORDERS05'});
  project.properties.qa = [{key: 'sap.id', value: 'sap'}];
  project.tasks[0].activities[0].config.resourceId = '${properties.sap.id}';
  assert.deepEqual(validateTaskDefinition(project, project.tasks[0], 'qa'), []);
});

test('Shared Variable activities validate the selected resource and accept old bindings', () => {
  const project = fixture();
  const task = project.tasks[0];
  task.kind = 'subtask';
  task.activities[0] = {id: 'listener', name: 'Start', type: 'start', config: {}};
  task.activities[1] = {id: 'parser', name: 'Read shared value', type: 'basic', config: {operation: 'get_shared_variable'}};
  const issues = () => validateTaskDefinition(project, task).filter(issue => issue.category === 'Shared Variable');
  assert.equal(issues().length, 1);
  task.activities[1].config.sharedVariableId = 'resource-1';
  assert.equal(issues().length, 1);
  project.shared_variables = [{id: 'resource-1', name: 'example', scope: 'job', value: 1}];
  assert.equal(issues().length, 0);
  task.activities[1].config = {operation: 'get_shared_variable', name: 'old-name', scope: 'application'};
  assert.equal(issues().length, 0);
});

for (const [scope, validate] of [
  ['task', project => validateTaskDefinition(project, project.tasks[0])],
  ['project', validateProjectDefinition],
]) {
  test(`${scope}: fetched connection IDoc needs no listener/parser mappings`, () => {
    const selectedIdoc = { idocType: 'ARTMAS05', schema: { type: 'object', properties: { segment: { type: 'string' } } } };
    const project = fixture({ selectedIdoc, idocCatalog: [selectedIdoc] });
    // Empty overrides occur when the activities predate the metadata fetch.
    project.tasks[0].activities[0].config.idocType = '';
    project.tasks[0].activities[1].config.idocType = '';
    assert.deepEqual(validate(project), []);
  });
  test(`${scope}: explicit activity or inherited connection type is accepted`, () => {
    const project = fixture({ idocType: 'ORDERS05' });
    project.tasks[0].activities[1].config.idocType = 'ARTMAS05';
    assert.deepEqual(validate(project), []);
  });
  test(`${scope}: a parser needs an XSD or the listener's IDoc type, never a connection`, () => {
    const selectedIdoc = { idocType: 'ARTMAS05', schema: '<x/>' };
    const project = fixture({ selectedIdoc, idocCatalog: [selectedIdoc] });
    const parser = project.tasks[0].activities[1];
    delete parser.config.resourceId;
    assert.deepEqual(validate(project), []); // the listener's definition
    parser.config.resourceId = 'deleted-connection';
    assert.deepEqual(validate(project), []);
    delete parser.config.resourceId;
    project.tasks[0].activities[0] = { id: 'listener', name: 'listener', type: 'timer', config: { scheduleMode: 'cron', cronExpression: '* * * * *' } };
    assert.deepEqual(validate(project).map(issue => issue.message), ['parser has no IDoc schema.']);
    parser.config.schemaId = 'orders';
    assert.deepEqual(validate(project).map(issue => issue.message), ['parser references a missing IDoc schema.']);
    project.schemas = [{ id: 'orders', name: 'ORDERS05.xsd', type: 'xsd', content: '<x/>' }];
    assert.deepEqual(validate(project), []);
    parser.config.parserEngine = 'SAP JIDocLib (when installed)';
    assert.deepEqual(validate(project).map(issue => issue.category), ['Connection']);
  });
  test(`${scope}: missing metadata is a configuration issue, not a mapping issue`, () => {
    const issues = validate(fixture());
    assert.equal(issues.length, 2);
    assert.ok(issues.every(issue => issue.severity === 'error' && issue.category === 'SAP IDoc configuration'));
  });
  test(`${scope}: an unrelated connection selection does not hide errors`, () => {
    const project = fixture();
    project.resources.push({ id: 'other', name: 'Other SAP', type: 'sap', config: { selectedIdoc: { idocType: 'ARTMAS05' } } });
    assert.equal(validate(project).filter(issue => issue.category === 'SAP IDoc configuration').length, 2);
  });
  test(`${scope}: real connection and messaging configuration errors remain`, () => {
    const project = fixture({ selectedIdoc: { idocType: 'ARTMAS05' } });
    project.tasks[0].activities[0].config.messagingSource = 'Kafka';
    project.tasks[0].activities[0].config.resourceId = 'missing';
    const issues = validate(project);
    assert.ok(issues.some(issue => issue.category === 'Connection'));
    assert.equal(issues.filter(issue => issue.category === 'SAP IDoc messaging').length, 2);
  });
}
