import assert from 'node:assert/strict';
import test, { after } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const vite = await createServer({ appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const { default: ActivityEditor, activityContract } = await vite.ssrLoadModule('/src/ActivityEditor.tsx');

const at = { x: 0, y: 0 };
const child = end => ({ id: 'child', name: 'Child', kind: 'subtask', groups: [], transitions: [{ source: 'Start', target: 'End' }], activities: [
  { id: 'Start', name: 'Start', type: 'start', config: {}, position: at }, { id: 'End', name: 'End', type: 'end', config: { inputMappings: end }, position: at }] });
const output = (config, called = child({ orderTotal: '${input.total}' })) => {
  const node = { id: 'Call', name: 'Call', type: 'call_task', position: at, config: { taskId: 'child', ...config } };
  const task = { id: 'caller', name: 'Caller', kind: 'starter', groups: [], transitions: [], activities: [node] };
  return renderToStaticMarkup(React.createElement(ActivityEditor, { tab: 'output', node, task, tasks: [task, called], resources: [], schemas: [], properties: [], update() {} }));
};

test('a waiting call offers what the End of the Sub Task returns', () => {
  const html = output({});
  assert.match(html, /orderTotal/);
  assert.doesNotMatch(html, /Started Sub Task ID|Started as a separate job/);
});

test('a spawned call offers only its start notice, never the End result', () => {
  for (const spawn of [true, 'true']) {
    const html = output({ spawn });
    assert.match(html, /Started Sub Task ID/);
    assert.match(html, /Started as a separate job/);
    assert.doesNotMatch(html, /orderTotal/);
  }
});

test('a call whose result is not known does not invent fields', () => {
  for (const html of [output({}, child({})), output({ taskId: '' })]) {
    assert.doesNotMatch(html, /Started Sub Task ID|Started as a separate job|Sub Task output/);
  }
});

test('Replay Messages can leave out the stored payload', () => {
  const field = activityContract({ type: 'basic', config: { operation: 'replay_messages' } }).configuration.find(item => item.key === 'metadataOnly');
  assert.equal(field.type, 'boolean');
});
