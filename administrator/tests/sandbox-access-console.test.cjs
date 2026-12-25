// Access control -> Sandbox deployments: what the Admin sees and what is sent.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../web/access-admin.js'), 'utf8');
const governance = fs.readFileSync(path.join(__dirname, '../web/governance.js'), 'utf8');

function panel(sandbox) {
  const context = vm.createContext({
    window: {}, document: { addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], getElementById: () => null },
    esc: value => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('"', '&quot;'),
    status: value => `[${value}]`, panel: (title, text, body, actions) => `${title}|${text}|${body}|${actions}`,
    isTechnology: () => true, api: async () => ({}), sandbox,
  });
  const start = source.indexOf('const accessAdmin=');
  const end = source.indexOf('async function setUpSandbox');
  vm.runInContext(source.slice(start, end) + '\naccessAdmin.sandbox=sandbox;globalThis.html=sandboxPanel();', context);
  return context.html;
}

test('the panel explains the Sandbox when it is off and offers one action', () => {
  const html = panel({ enabled: false, machines: [], teams: [] });
  assert.match(html, /\[OFF\]/);
  assert.match(html, /data-access-admin="sandbox"/);
  assert.doesNotMatch(html, /sandbox-off/);
  assert.match(html, /Git Actions deploys dev, qa, pre and prod/);
});

test('the panel names the space, escapes it and shows a problem', () => {
  const html = panel({ enabled: true, name: '<b>Play</b>', dataPlaneId: 'box', namespace: 'sandbox', teamId: 't1', maxApplications: 5, applications: 2,
    allowedNetworks: [], problem: 'Machine paused', machines: [{ id: 'box', name: 'Sandbox server' }], teams: [{ id: 't1', name: 'Orders' }] });
  assert.match(html, /&lt;b>Play|&lt;b&gt;Play/);
  assert.match(html, /Sandbox server/);
  assert.match(html, /any address/);
  assert.match(html, /Machine paused/);
  assert.match(html, /sandbox-off/);
});

test('an older server without the setting shows no panel', () => assert.equal(panel(null), ''));

test('a new service account has a username for the pipeline', () => {
  assert.match(governance, /MINA_DEPLOY_USERNAME/);
  assert.match(governance, /MINA_DEPLOY_PASSWORD/);
  const pattern = /pattern="([^"]+)"/.exec(governance.slice(governance.indexOf('username')))?.[1];
  if (pattern) assert.ok(new RegExp(`^(?:${pattern.replaceAll('\\\\', '\\')})$`, 'v').test('github-dev'));
});
