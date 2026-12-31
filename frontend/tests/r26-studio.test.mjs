import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server, view, saved, attention, main;
before(async () => {
  server = await createServer({ configFile: false, root: new URL('..', import.meta.url).pathname.replace(/^\/([A-Z]:)/i, '$1'), server: { middlewareMode: true }, appType: 'custom', logLevel: 'error', optimizeDeps: { noDiscovery: true, include: [] } });
  [view, saved, attention] = await Promise.all(['canvasViewport', 'savedProjects', 'attention'].map(name => server.ssrLoadModule(`/src/${name}.ts`)));
  main = (await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8')).replaceAll('\r\n', '\n');
});
after(() => server.close());

// ---- opening a project with a library ----
test('opening a project never adds a step to the tasks of a library', () => {
  const [, lacks] = /const lacksTaskEnd = \(task: Task\) => (.+);\n/.exec(main);
  const lacksTaskEnd = new Function('task', 'isTaskTerminal', `return ${lacks}`);
  const terminal = item => item.type === 'end' || item.type === 'http_response';
  assert.equal(lacksTaskEnd({ library_origin: { alias: 'log' }, activities: [] }, terminal), false, 'the project would show unsaved changes on opening');
  assert.equal(lacksTaskEnd({ activities: [{ type: 'start' }] }, terminal), true);
  assert.equal(lacksTaskEnd({ activities: [{ type: 'http_response' }] }, terminal), false);
  assert.match(main, /const missingEnd = latestProject\.current\.tasks\.some\(lacksTaskEnd\);/);
  assert.match(main, /const ensureTaskEnd = \(task: Task\): Task => \{\n  if \(!lacksTaskEnd\(task\)\) return task;/);
});

// ---- canvas ----
const visible = (center, zoom, size) => view.centeredCanvasScroll(center, size, zoom);
test('the wheel zooms around the pointer', () => {
  const size = { width: 800, height: 400, left: 900, top: 700 }, pointer = { x: 600, y: 100 };
  for (const deltaY of [-120, 120, -100]) {
    const next = view.wheelZoomView({ deltaY }, pointer, size, 1);
    const scroll = visible(next.center, next.zoom, size);
    assert.ok(Math.abs((scroll.left + pointer.x) / next.zoom - 1500) < 1e-6 && Math.abs((scroll.top + pointer.y) / next.zoom - 800) < 1e-6, String(deltaY));
    assert.equal(next.zoom > 1, deltaY < 0);
  }
});
test('the wheel stays within the zoom limits', () => {
  const size = { width: 800, height: 400, left: 0, top: 0 };
  assert.equal(view.wheelZoomView({ deltaY: -100 }, { x: 0, y: 0 }, size, view.MAX_CANVAS_ZOOM).zoom, view.MAX_CANVAS_ZOOM);
  assert.equal(view.wheelZoomView({ deltaY: 100 }, { x: 0, y: 0 }, size, view.MIN_MANUAL_CANVAS_ZOOM).zoom, view.MIN_MANUAL_CANVAS_ZOOM);
});
test('a touchpad zooms in small steps, a line-wise wheel in the same steps as a mouse', () => {
  const size = { width: 800, height: 400, left: 0, top: 0 }, zoom = wheel => view.wheelZoomView(wheel, { x: 0, y: 0 }, size, 1).zoom;
  assert.ok(zoom({ deltaY: -2 }) > 1 && zoom({ deltaY: -2 }) < 1.03);
  assert.equal(zoom({ deltaY: -3, deltaMode: 1 }), zoom({ deltaY: -100 }));
  assert.equal(zoom({ deltaY: 0 }), 1);
});
test('the overview shows the whole task in the room it has', () => {
  for (const content of [{ width: 1400, height: 750 }, { width: 9000, height: 300 }, { width: 500, height: 20000 }]) {
    const scale = view.overviewScale(content, { width: 220, height: 140 });
    assert.ok(content.width * scale <= 220.001 && content.height * scale <= 140.001);
    assert.ok(Math.abs(content.width * scale - 220) < .001 || Math.abs(content.height * scale - 140) < .001);
  }
});
test('a click in the overview brings that point to the middle', () => {
  assert.deepEqual(view.overviewScroll({ x: 2000, y: 1000 }, { width: 800, height: 400 }, .5), { left: 600, top: 300 });
  assert.deepEqual(view.overviewScroll({ x: 10, y: 10 }, { width: 800, height: 400 }, 1), { left: 0, top: 0 });
});

// ---- saved projects ----
const projects = [
  { id: 'a', name: 'Orders 10', environment: 'local', changedAt: '2026-01-01T10:00:00+00:00' },
  { id: 'b', name: 'orders 9', environment: 'local', changedAt: '2026-03-01T10:00:00+00:00' },
  { id: 'c-77ff', name: 'Billing', environment: 'dev', changedAt: '' },
];
test('saved projects are listed with the latest change first', () => {
  assert.deepEqual(saved.listedProjects(projects, '', 'changed').map(item => item.id), ['b', 'a', 'c-77ff']);
  assert.deepEqual(saved.listedProjects(projects, '', 'name').map(item => item.id), ['c-77ff', 'b', 'a'], 'numbers sort as numbers');
  assert.deepEqual(projects.map(item => item.id), ['a', 'b', 'c-77ff'], 'the list itself is not changed');
});
test('saved projects are found by any words and by the short id', () => {
  assert.deepEqual(saved.listedProjects(projects, ' 9 ORDERS ', 'name').map(item => item.id), ['b']);
  assert.deepEqual(saved.listedProjects(projects, '77ff', 'name').map(item => item.id), ['c-77ff']);
  assert.deepEqual(saved.listedProjects(projects, 'nothing', 'name'), []);
});
test('the time of the last change is easy to read', () => {
  const now = new Date(2026, 5, 15, 9, 0);
  assert.match(saved.changedLabel(new Date(2026, 5, 15, 0, 5).toISOString(), now, 'en-GB'), /^Today 00:05$/);
  assert.match(saved.changedLabel(new Date(2026, 5, 14, 23, 55).toISOString(), now, 'en-GB'), /^Yesterday 23:55$/);
  assert.equal(saved.changedLabel(new Date(2025, 11, 1).toISOString(), now, 'en-GB'), '1 Dec 2025');
  for (const missing of [undefined, '', 'nonsense']) assert.equal(saved.changedLabel(missing, now), '');
});
test('a copy gets a free name', () => {
  assert.equal(saved.copyName('Orders', []), 'Orders-Copy');
  assert.equal(saved.copyName('Orders', [{ name: 'orders-copy' }, { name: 'Orders-Copy-2' }]), 'Orders-Copy-3');
  assert.ok(saved.copyName('x'.repeat(120), []).length <= 120);
});

// ---- attention ----
test('Attention finds a problem by task, message and advice', () => {
  const items = [{ area: 'Flow', message: 'Read-Order needs Path.', remedy: 'Fill this in.' }, { area: 'Connections', message: 'Db needs Host.', remedy: 'Open the connection.' }];
  assert.equal(attention.attentionMatches(items, '  ').length, 2);
  assert.deepEqual(attention.attentionMatches(items, 'flow PATH'), [items[0]]);
  assert.deepEqual(attention.attentionMatches(items, 'open host'), [items[1]]);
  assert.deepEqual(attention.attentionMatches(items, 'flow host'), []);
});

test('snippets speak of loops, not groups', async () => {
  assert.doesNotMatch(await readFile(new URL('../src/SnippetsDialog.tsx', import.meta.url), 'utf8'), /\} group/);
});
