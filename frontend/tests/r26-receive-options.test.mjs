import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server, review, editor, defaults;
before(async () => {
  server = await createServer({ configFile: false, root: new URL('..', import.meta.url).pathname.replace(/^\/([A-Z]:)/i, '$1'), server: { middlewareMode: true }, appType: 'custom', logLevel: 'error', optimizeDeps: { noDiscovery: true, include: [] } });
  review = (await server.ssrLoadModule('/src/projectReview.ts')).reviewProject;
  [editor, defaults] = await Promise.all(['ActivityEditor.tsx', 'activityDefaults.ts'].map(name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8')));
});
after(() => server.close());

function findings(config, more = []) {
  const step = (id, type, settings = {}) => ({ id, name: id, type, position: { x: 0, y: 0 }, config: settings });
  const activities = [step('Start', 'start'), step('Read', 'basic', { operation: 'mqtt_receive', topicFilter: 'a', ...config }), ...more.map(type => step(`Extra-${type}`, type)), step('End', 'end')];
  const project = { id: 'p', name: 'P', active_environment: 'local', active_task_id: 't', resources: [], schemas: [], libraries: [], test_suites: [],
    properties: { local: [{ key: 'mqtt.mode', value: 'Client', data_type: 'string' }] },
    tasks: [{ id: 't', name: 'T', kind: 'starter', package_path: 'Default', activities, groups: [],
      transitions: activities.slice(1).map((item, index) => ({ id: `e${index}`, source: activities[index].id, target: item.id, type: 'success' })) }] };
  const result = review(project, { validate: () => [], activityFields: () => [], missingFields: () => [], connectionFields: () => [] });
  return (result.findings || result).filter(item => /received again|never confirmed/.test(item.title)).map(item => [item.title, item.message]);
}
const kept = { qos: 1, clientId: 'c', cleanSession: false };

test('MINA Review accepts an MQTT receiver that acknowledges on receipt', () => {
  for (const config of [{}, { acknowledgeMode: 'Auto', qos: '0', cleanSession: true }]) assert.deepEqual(findings(config), []);
});
test('MINA Review names every setting a later acknowledgement needs', () => {
  const [[title, message]] = findings({ acknowledgeMode: 'After job succeeds', qos: '0', cleanSession: true });
  assert.match(title, /cannot be received again/);
  assert.match(message, /Quality of service 1.*Client ID.*Clean session off/);
  assert.match(findings({ ...kept, acknowledgeMode: 'After job succeeds', cleanSession: undefined })[0][1], /needs Clean session off/, 'clean is the default');
  assert.deepEqual(findings({ ...kept, acknowledgeMode: 'After job succeeds' }), []);
});
test('MINA Review reports a Client receiver without Confirm Message', () => {
  assert.match(findings({ ...kept, acknowledgeMode: 'Client' })[0][0], /never confirmed/);
  assert.match(findings({ ...kept, acknowledgeMode: '${properties.mqtt.mode}' })[0]?.[0] || '', /never confirmed/, 'a property is read');
  assert.deepEqual(findings({ ...kept, acknowledgeMode: 'Client' }, ['confirm']), []);
});
test('a mapped setting is known only at run time and is not reported', () => {
  assert.deepEqual(findings({ acknowledgeMode: 'After job succeeds', qos: 1, cleanSession: false, inputMappings: { clientId: '${last.id}' } }), []);
});
test('the editor offers the new choices and new activities start with today\'s behaviour', () => {
  assert.match(editor, /f\("acknowledgeMode", "Acknowledge mode", "select", "Auto acknowledges on receipt[^\n]*options:\["Auto", "After job succeeds", "Client"\]/);
  assert.equal(editor.match(/^ {8}longValues,\r?$/gm).length, 3, 'Post IDoc, IDoc Renderer and IDoc Reader');
  assert.match(defaults, /mqtt_receive: \{[^}]*acknowledgeMode: "Auto"/);
  assert.match(defaults, /longValuePolicy: "Cut and warn"/);
});
