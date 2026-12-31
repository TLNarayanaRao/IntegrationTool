import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = path => readFile(new URL(`../src/${path}`, import.meta.url), 'utf8');
const load = async path => import(`data:text/javascript;base64,${Buffer.from(ts.transpileModule(await read(path), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString('base64')}`);

test('production properties open for editing without becoming the Run environment', async () => {
  const main = await read('main.tsx');
  assert.match(main, /if \(studioEnvironmentEnabled\(name\)\) setProject\(\(p\) => \(\{ \.\.\.p, active_environment: name \}\)\);\s*setPropertyEditor\(name\);/);
  assert.match(main, /\{propertyEditor && \(\s*<PropertyEditor/);
  assert.equal(main.match(/Production cannot be used for Run or Debug/g).length, 2);
  assert.match(main, /<option key=\{name\} value=\{name\} disabled=\{!studioEnvironmentEnabled\(name\)\}>/);
});

test('production can be packaged and deployed, and is checked before packaging', async () => {
  const main = await read('main.tsx');
  assert.match(main, /<PackageDialog key=\{project\.id\} [^\n]*?packaging=\{project\.packaging\} environments=\{Object\.keys\(project\.properties\)\} /);
  const check = main.slice(main.indexOf('const validateProjectDefinition ='), main.indexOf('type ProjectSaveLocation ='));
  assert.doesNotMatch(check, /studioEnvironmentEnabled/);
  // Nobody deploys to production by accident: it is ticked only when a saved package chose it.
  assert.match(await read('PackageDialog.tsx'), /savedProfiles\.length \? savedProfiles : \[[^\]]+\]\.filter\(name => environments\.includes\(name\) && studioEnvironmentEnabled\(name\)\)/);
});

test('adding missing properties never copies a production value into another environment', async () => {
  const { addMissingProperties } = await load('environmentCompare.ts');
  const property = (key, value) => ({ key, value, data_type: 'string' });
  const { properties, added } = addMissingProperties({ local: [property('a', 'x')], production: [property('url', 'https://live')] },
    ['production', 'local'], ['a', 'url'], name => name === 'production');
  assert.equal(added, 2);
  assert.deepEqual(properties.local, [property('a', 'x'), property('url', '')]);
  assert.deepEqual(properties.production, [property('url', 'https://live'), property('a', 'x')]);
});
