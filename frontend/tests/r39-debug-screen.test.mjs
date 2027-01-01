import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { createServer } from 'vite';

const main = (await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8')).replace(/\r\n/g, '\n');
const server = await createServer({ configFile: false, root: new URL('..', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'), server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', logLevel: 'error', optimizeDeps: { noDiscovery: true } });
test.after(() => server.close());
const { default: ExecutionEndpoints } = await server.ssrLoadModule('/src/ExecutionEndpoints.tsx');
const { default: ExecutionLogView, detailSummary, filterExecutionLogs } = await server.ssrLoadModule('/src/ExecutionLogView.tsx');
const { createElement } = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const endpoint = index => ({ taskId: `t${index}`, activityId: 'in', name: `Receiver ${index}`, methods: ['GET'], url: `http://localhost:8080/${index}`, taskName: `Task ${index}`, taskStatus: 'listening' });

test('every hosted endpoint is listed with its task', () => {
  const html = renderToStaticMarkup(createElement(ExecutionEndpoints, { endpoints: [0, 1, 2].map(endpoint), selectedTaskId: 't1', onSelectTask() {}, onDownload() {} }));
  for (const index of [0, 1, 2]) assert.match(html, new RegExp(`http://localhost:8080/${index}<`));
  assert.match(html, /LIVE ENDPOINTS · 3/);
  assert.equal(html.match(/Show this task/g).length, 2);
  const mixed = renderToStaticMarkup(createElement(ExecutionEndpoints, { endpoints: [endpoint(0), { ...endpoint(1), kind: 'subscription', destination: 'q' }], onDownload() {} }));
  assert.match(mixed, /LIVE ENDPOINTS AND RECEIVERS · 2/);
  assert.equal(renderToStaticMarkup(createElement(ExecutionEndpoints, { endpoints: [], onDownload() {} })), '');
});

test('the log shows the data of a step and finds text in it', () => {
  const entries = [{ level: 'INFO', message: 'Activity completed', details: { input: { id: 7 }, output: { total: 'forty-two' } } }, { level: 'INFO', message: 'older', details: null }];
  const html = renderToStaticMarkup(createElement(ExecutionLogView, { entries, active: false, onDownload() {}, resolveActivity: () => undefined, onOpenActivity() {} }));
  assert.match(html, /<b>Input<\/b>/);
  assert.match(html, /forty-two/);
  assert.match(html, /Expand details/);
  assert.match(html, /latest 200 steps/);
  assert.equal(filterExecutionLogs(entries, '', 'forty-two', '').length, 1);
  assert.equal(detailSummary('x'.repeat(200)).length, 161);
  assert.equal(detailSummary(undefined), '(empty)');
});

test('Debug is a tab beside the configuration tabs, and the configuration tabs stay above the log', () => {
  assert.match(main, /\{configurationTabs\}\{executionTab\}/);
  assert.match(main, /execution-tabs">\{editorOpen && configurationTabs\}\{executionTab/);
  assert.match(main, /const executionTab = \(executionActive \|\| debugState \|\| runtimeState\)/);
  assert.match(main, /const openConfigTab = [^\n]*setActiveTab\(tab\); setExecutionPanelOpen\(false\)/);
  assert.match(main, /active-execution`[\s\S]{0,900}setEndpoints\(found\.batch\.endpoints/);
  assert.match(main, /setEndpoints\(hosted \|\| view\?\.endpoints \|\| \[\]\)/);
});
