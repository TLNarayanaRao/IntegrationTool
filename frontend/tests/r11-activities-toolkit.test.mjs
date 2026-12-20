import assert from 'node:assert/strict';
import {existsSync, readFileSync} from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const read = path => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');
const load = async path => {
  const {outputText} = ts.transpileModule(read(path), {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}});
  return import('data:text/javascript,' + encodeURIComponent(outputText));
};
const OPERATIONS = ['webhook_verify', 'webhook_sign', 'hash_payload', 'schedule_window', 'render_template', 'json_patch',
  'query_records', 'odata_query'];
const f = (key, label, type = 'text', help = '') => ({key, label, type, help});
const d = (key, label, type = 'string', required = false, help = '') => ({key, label, type, required, help});

test('every toolkit activity has a complete editor contract with typed faults', async () => {
  const {integrationToolkitContracts} = await load('src/activities/integrationToolkit.ts');
  const contracts = integrationToolkitContracts(f, d);
  assert.deepEqual(Object.keys(contracts).sort(), [...OPERATIONS].sort());
  for (const [operation, contract] of Object.entries(contracts)) {
    assert.ok(contract.configuration.length > 0 && contract.output.length > 0, operation);
    for (const field of [...contract.configuration, ...contract.input, ...contract.output]) {
      assert.ok(field.help && field.help.length > 15, `${operation}.${field.key} needs help text`);
    }
    const faults = contract.errors.map(error => error.type);
    assert.equal(new Set(faults).size, faults.length, operation);
    for (const error of contract.errors) assert.ok(error.description.length > 15, `${operation} ${error.type}`);
  }
  const faults = operation => contracts[operation].errors.map(error => error.type);
  assert.ok(faults('webhook_verify').includes('WEBHOOK_SIGNATURE_INVALID'));
  assert.ok(faults('webhook_verify').includes('WEBHOOK_TIMESTAMP_INVALID'));
  assert.ok(faults('hash_payload').includes('CHECKSUM_MISMATCH'));
  assert.ok(faults('schedule_window').includes('OUTSIDE_SCHEDULE_WINDOW'));
  assert.ok(faults('render_template').includes('TEMPLATE_SYNTAX'));
  assert.ok(faults('json_patch').includes('JSON_PATCH_TEST_FAILED'));
  assert.ok(faults('odata_query').includes('ODATA_ERROR'));
  for (const operation of ['webhook_verify', 'webhook_sign']) {
    const secret = contracts[operation].configuration.find(field => field.key === 'signingSecret');
    assert.ok(secret.secret && secret.propertyBrowse, operation);
  }
});

test('the toolkit contracts live outside the editor chunk and are documented', () => {
  const editor = read('src/ActivityEditor.tsx');
  assert.match(editor, /from "\.\/activities\/integrationToolkit"/);
  assert.match(read('vite.config.ts'), /activity-packs/);
  assert.match(read('scripts/build-documentation.mjs'), /integrationToolkitContracts/);
  const documentation = read('src/activityDocumentation.ts');
  for (const operation of OPERATIONS) assert.match(documentation, new RegExp(`\\b${operation}\\b`), operation);
});

test('the palette offers every toolkit activity with a bundled icon', () => {
  const main = read('src/main.tsx');
  for (const operation of OPERATIONS) {
    const entry = main.match(new RegExp(`operation:\\s*"${operation}"[^}]*`));
    assert.ok(entry, `${operation} is in the palette`);
    const icon = entry[0].match(/([\w-]+\.svg)/);
    assert.ok(icon && existsSync(new URL(`../src/assets/activity-icons/${icon[1]}`, import.meta.url)), operation);
  }
  assert.match(main, /"Data Toolkit"/);
});

test('AI Build can use every toolkit activity', () => {
  const catalog = read('../backend/app/ai_activity_catalog.json');
  for (const operation of OPERATIONS) assert.match(catalog, new RegExp(`"operation": ?"${operation}"`), operation);
});

test('the Webhook Order Gateway sample is registered and keeps secrets in properties', () => {
  const catalog = JSON.parse(read('public/samples/catalog.json'));
  const entry = catalog.find(item => item.id === 'webhook-order-gateway');
  assert.ok(entry && entry.ready);
  const project = JSON.parse(read(`public${entry.file}`));
  const used = new Set(project.tasks.flatMap(task => task.activities.map(activity => activity.config.operation)));
  for (const operation of OPERATIONS.filter(operation => operation !== 'odata_query')) assert.ok(used.has(operation), operation);
  for (const task of project.tasks) for (const activity of task.activities) {
    if (activity.config.signingSecret) assert.match(activity.config.signingSecret, /^\$\{properties\./);
  }
  assert.match(read('../docs/STUDIO_SAMPLE_PROJECTS.md'), /webhook-order-gateway\.json/);
});
