import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
import { linkPropertyNames } from "./property-names-source.mjs";

const read = path => readFile(new URL(`../src/${path}`, import.meta.url), 'utf8');
const url = async (path, imports = {}) => {
  let code = ts.transpileModule(linkPropertyNames(await read(path)), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  for (const [from, to] of Object.entries(imports)) code = code.replaceAll(`"${from}"`, `"${to}"`);
  return 'data:text/javascript;base64,' + Buffer.from(code).toString('base64');
};
const { scanAttention, attentionForLaunch } = await import(await url('attention.ts', {
  './connectionChecks': await url('connectionChecks.ts'), './executionSetup': await url('executionSetup.ts', {
    './taskEntry': 'data:text/javascript,export const starterMode = 0, taskEntryActivities = 0, mcpToolTasks = () => []' }) }));

const activity = (id, type, config = {}) => ({ id, name: id, type, config });
const task = (id, activities, more = {}) => ({ id, name: id, kind: 'starter', activities, transitions: [], groups: [], ...more });
const project = (more = {}) => ({ id: 'p', name: 'Orders', active_environment: 'local', tasks: [], resources: [], schemas: [],
  properties: { local: [], test: [], production: [] }, libraries: [], ...more });
const rules = (more = {}) => ({
  validate: () => [],
  missingFields: item => item.type === 'jdbc' && !item.config.host ? ['Host'] : [],
  activityFields: item => item.config.fields || [],
  ...more,
});
const required = (key, label) => ({ key, label, required: true });
const scan = (value, more, environment = 'local') => scanAttention(value, environment, rules(more));

test('a complete project has nothing to list', () => {
  const value = project({ tasks: [task('Main', [activity('Query', 'jdbc', { resourceId: 'db' })])], resources: [{ id: 'db', name: 'DB', type: 'jdbc', config: { host: 'h' } }] });
  assert.deepEqual(scan(value), []);
});

test('missing settings of used connections and activities stop a run', () => {
  const value = project({
    tasks: [task('Main', [activity('Query', 'jdbc', { resourceId: 'db' }), activity('Limit', 'basic', { fields: [required('ratePerSecond', 'Rate')] })])],
    resources: [{ id: 'db', name: 'DB', type: 'jdbc', config: { host: '${properties.db.host}' } }, { id: 'spare', name: 'Spare', type: 'jdbc', config: {} }],
    properties: { local: [{ key: 'db.host', value: '' }], test: [{ key: 'db.host', value: 'server' }] },
  });
  assert.deepEqual(scan(value).map(item => [item.message, item.blocking, item.area]), [
    ['Limit needs Rate.', true, 'Main'], ['DB needs Host.', true, 'Connections'], ['Spare needs Host.', false, 'Connections']]);
  assert.deepEqual(scan(value, {}, 'test').filter(item => item.blocking).map(item => item.message), ['Limit needs Rate.']);
});

test('mapped inputs and settings with a runtime default are not reported', () => {
  const value = project({ tasks: [task('Main', [
    activity('Mapped', 'basic', { fields: [required('topic', 'Topic')], inputMappings: { topic: '${input.topic}' } }),
    activity('Claim', 'basic', { fields: [required('namespace', 'Namespace')] }),
    activity('Publish', 'basic', { operation: 'mqtt_publish', fields: [required('port', 'Port')] }),
    activity('Zero', 'basic', { fields: [required('port', 'Port')], port: 0 }),
  ])] });
  assert.deepEqual(scan(value), []);
});

test('a required field that the settings hide is not missing', async () => {
  const main = await read('main.tsx');
  assert.match(main, /activityFields: .*configuration\.filter\(\(field: any\) => !field\.when \|\| field\.when\(activity\.config\)\)/);
});

test('in-memory connections and a Parse that reads the previous step do not stop a run', () => {
  const value = project({
    tasks: [task('Main', [activity('Send', 'jdbc', { resourceId: 'memory' }), activity('Parse', 'json', { operation: 'parse' }), activity('Render', 'json', { operation: 'render' })])],
    resources: [{ id: 'memory', name: 'Memory', type: 'jdbc', config: { mode: 'memory' } }],
  });
  const missing = (activityId) => ({ id: activityId, severity: 'error', category: 'Input mapping', taskId: 'Main', activityId, remedy: '',
    message: `${activityId} / source: Required input is missing. Map a value or configure a supported default.` });
  assert.deepEqual(scan(value, { validate: () => [missing('Parse'), missing('Render')] }).map(item => [item.activityId, item.blocking]), [['Parse', false], ['Render', true]]);
});

test('validator findings about packaging or another environment are left out', () => {
  const finding = (id, category, target, severity = 'mapping') => ({ id, severity, category, message: `${id} is missing`, remedy: '', target });
  const found = scan(project(), { validate: value => {
    assert.equal(value.active_environment, 'local');
    return [finding('packaging', 'Packaging', { kind: 'packaging' }, 'warning'), finding('db.host', 'Property mapping', { kind: 'properties', id: 'local' }),
      finding('db.port', 'Property mapping', { kind: 'properties', id: 'test' }), finding('other', 'Properties', { kind: 'properties', id: 'local' }, 'warning')];
  } });
  assert.deepEqual(found.map(item => [item.id, item.blocking]), [['db.host', true]]);
});

test('library problems are warnings that name the library and never block', () => {
  const origin = { alias: 'log', public: true };
  const value = project({
    tasks: [task('Main', [activity('Call', 'call_task', { taskId: 'lib' })]), task('lib', [], { kind: 'subtask', library_origin: origin })],
    resources: [{ id: 'mlib:log--db', name: 'Log DB', type: 'jdbc', config: {}, library_origin: origin }],
    properties: { local: [{ key: 'library.log.url', value: '' }, { key: 'library.log.note', value: '' }] },
    libraries: [{ alias: 'log', library: { name: 'Logging', version: '1.0.0' }, requires_republish: true, profile_defaults: [
      { key: 'library.log.url', required: true }, { key: 'library.log.queue', required: true }, { key: 'library.log.note', required: false }] }],
  });
  const found = scan(value, { validate: () => [{ id: 'x', severity: 'mapping', category: 'Property mapping', message: 'library.log.queue is referenced but missing', remedy: '', target: { kind: 'properties', id: 'local' } }] });
  assert.deepEqual(found.map(item => item.message), ['Log DB needs Host.', 'Logging 1.0.0 is an older release that cannot be exported.',
    'library.log.url is empty in local.properties.', 'library.log.queue is missing from local.properties.']);
  assert(found.every(item => !item.blocking && item.severity === 'warning' && item.area === 'Library: log'));
  assert.deepEqual(attentionForLaunch(found, value, ['Main'], 'local'), []);
});

test('a run is checked only for its own tasks and the subtasks they call', () => {
  const value = project({
    tasks: [task('Main', [activity('Call', 'call_task', { taskId: 'Sub' })]),
      task('Sub', [activity('Query', 'jdbc', { resourceId: 'db', sql: '${properties.sql}' })], { kind: 'subtask' }), task('Other', [activity('Bad', 'basic')])],
    resources: [{ id: 'db', name: 'DB', type: 'jdbc', config: {} }, { id: 'other', name: 'Other DB', type: 'jdbc', config: {} }],
  });
  const error = (taskId, id) => ({ id, severity: 'error', category: 'Activity', message: id, remedy: '', taskId });
  const items = scan(value, { validate: () => [error('Sub', 'sub'), error('Other', 'other'),
    { id: 'sql', severity: 'mapping', category: 'Property mapping', message: 'sql is referenced but missing', remedy: '', target: { kind: 'properties', id: 'local' } }] });
  assert.deepEqual(attentionForLaunch(items, value, ['Main'], 'local').map(item => item.id), ['sub', 'sql', 'connection-db']);
  assert.deepEqual(attentionForLaunch(items, value, ['Other'], 'local').map(item => item.id), ['other']);
  assert.deepEqual(attentionForLaunch(items, value, [], 'local'), []);
});

test('Studio shows Attention only for an open project and asks before starting', async () => {
  const main = (await read('main.tsx')).replace(/\r\n/g, '\n'), center = await read('AttentionCenter.tsx');
  assert.match(main, /\{!closed && <AttentionCenter key=\{project\.id\} project=\{project\}/);
  assert.match(main, /setAttentionLaunch\(\{ launches, start: \(\) => \{/);
  assert.match(main, /label: "Attention",[^\n]*disabled: closed/);
  assert.match(main, /map\(\(\{ key, value, data_type \}\) => \(\{ key, value, data_type \}\)\)/, 'the required flag stays out of saved properties');
  assert.match(center, /<ModalLayer><section className="attention-window" role="dialog" aria-modal="true"/);
  assert.match(center, /Run anyway/);
  assert.match(center, /!item\.options\.mockSuite/);
});

test('validation accepts what the runtime accepts', async () => {
  const main = await read('main.tsx'), editor = await read('ActivityEditor.tsx');
  assert.match(main, /outputMode === "file" && !String\(item\.config\.filePath \|\| item\.config\.inputMappings\?\.filePath/, 'a mapped workbook path counts');
  assert.match(main, /missing: "a service account JSON or file"/, 'either credential is enough');
  assert.match(main, /field\.missing \?\? field\.label\)\.filter\(Boolean\)/);
  assert.match(editor, /asyncapi_validate:[^\n]*output:\[\]/, 'the validated event itself is returned');
  assert.match(editor, /earlier\.has\(error\.match\(\/\^Unknown mapping source/, 'a catch can read activities that already ran');
  assert.match(editor, /declared\.length \|\| returned\.includes\("result"\) \? declared/, 'a subtask without an End schema returns what it maps');
});
