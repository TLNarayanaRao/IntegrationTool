// A new HTTP connection is a client or a server; the older combined one stays usable but is not offered.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createServer } from 'vite';

const vite = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
test.after(() => vite.close());
const { matchesConnection } = await vite.ssrLoadModule('/src/SharedConnectionSelect.tsx');
const main = readFileSync(new URL('../src/main.tsx', import.meta.url), 'utf8');
const dialog = readFileSync(new URL('../src/SharedConnectionDialog.tsx', import.meta.url), 'utf8');

test('the create menu offers HTTP Client and HTTP Server only', () => {
  const menu = main.slice(main.indexOf('<b>Create shared connection</b>'), main.indexOf('] as const', main.indexOf('<b>Create shared connection</b>')));
  assert.match(menu, /"http_client",\s+"http_server",\s+"ftp"/);
  assert.doesNotMatch(menu, /"http",/);
  assert.doesNotMatch(main, /Legacy combined/);
});

test('an older combined connection, with or without a stored role, still fits both kinds of activity', () => {
  for (const config of [{ connectorMode: 'both' }, {}]) for (const kind of ['http_client', 'http_server'])
    assert.equal(matchesConnection({ id: 'a', type: 'http', name: 'a', config }, kind), true);
  assert.equal(matchesConnection({ id: 'a', type: 'http', name: 'a', config: { connectorMode: 'client' } }, 'http_server'), false);
});

test('the role "both" is a choice only for a connection that was saved with it', () => {
  const filter = dialog.match(/field\.options\?\.filter\((\(option: string\) => .+)\);\n/)[1].replace('option: string', 'option');
  const roles = saved => {
    const field = { key: 'connectorMode', options: ['client', 'server', 'both'] };
    const keep = new Function('type', 'field', 'original', 'resolvedConfig', `return ${filter}`)('http', field, { config: { connectorMode: saved } }, { connectorMode: 'client' });
    return field.options.filter(keep);
  };
  assert.deepEqual(roles('client'), ['client', 'server']);
  assert.deepEqual(roles('both'), ['client', 'server', 'both']);
  const authentication = { key: 'authentication', options: ['None', 'Digest', 'LDAP'] };
  const keep = role => authentication.options.filter(new Function('type', 'field', 'original', 'resolvedConfig', `return ${filter}`)('http', authentication, { config: {} }, { connectorMode: role }));
  assert.deepEqual([keep('client'), keep('server'), keep('both')], [['None', 'Digest'], ['None', 'LDAP'], ['None', 'Digest', 'LDAP']]);
});

test('sample projects use one role per HTTP connection', () => {
  for (const name of ['orders-api-kafka', 'outbound-rest-client', 'rest-service']) {
    const project = JSON.parse(readFileSync(new URL(`../public/samples/${name}.json`, import.meta.url), 'utf8'));
    for (const item of project.resources.filter(entry => entry.type === 'http')) assert.match(item.config.connectorMode, /^(client|server)$/, `${name}: ${item.name}`);
  }
});

test('the editor opens an older connection with its role shown', () => {
  assert.match(dialog, /type === "http" && !value\.config\.connectorMode\) value\.config\.connectorMode = "both"/);
});
