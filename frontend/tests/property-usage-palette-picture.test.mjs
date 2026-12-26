import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { createServer } from 'vite';

const vite = await createServer({ appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, ws: false }, optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const { propertyUsage, propertyUsageCsv } = await vite.ssrLoadModule('/src/propertyUsage.ts');
const { projectReferences, locationTask } = await vite.ssrLoadModule('/src/projectSearch.ts');
const { unusedItems } = await vite.ssrLoadModule('/src/unusedItems.ts');
const { findPaletteItems, loadFavorites, paletteKey, saveFavorites, FAVORITE_LIMIT } = await vite.ssrLoadModule('/src/paletteFavorites.ts');
const { nameLines, pictureScale, taskPictureSvg } = await vite.ssrLoadModule('/src/taskPicture.ts');

const property = (key, value, data_type = 'string') => ({ key, value, data_type });
const project = () => ({
  name: 'Orders', active_environment: 'dev', schemas: [],
  properties: {
    dev: [property('api.url', 'https://dev'), property('api.key', 'typed-secret', 'password'), property('limits', { max: 5 }, 'json'), property('connections.db.host', 'h1'),
      property('alias', '${properties.api.url}'), property('spare', 'x'), property('runtime.logDirectory', '')],
    prod: [property('api.url', 'https://prod'), property('api.key', 'other-secret', 'password'), property('limits', { max: 9 }, 'json'), property('connections.db.host', 'h2')],
  },
  resources: [{ id: 'db', name: 'Db', type: 'jdbc', config: { host: '${connections.db.host}', password: '${properties.api.key}' } }],
  tasks: [{ id: 't', name: 'Main', kind: 'starter', package_path: 'Sales', activities: [
    { id: 'Call', name: 'Call', type: 'http', config: { url: '${properties.alias}/a', limit: '${properties.limits.max}', gone: '${properties.api.nowhere}', text: '__mina_constant__:${properties.also.not}' } }],
    groups: [{ id: 'g1', name: 'Each', type: 'for_each', member_activity_ids: ['Call'], config: { count: '${properties.limits.max}' } }],
    transitions: [{ id: 'e1', source: 'Call', target: 'Call', condition: "${properties.api.url} = 'x'" }] }],
});

test('Property Usage lists every reader, missing environments and names that do not exist', () => {
  const rows = new Map(propertyUsage(project()).map(row => [row.key, row]));
  assert.deepEqual([...rows].map(([key, row]) => [key, row.state, row.uses.map(use => use.name).sort().join()]).sort(), [
    ['alias', 'used', 'Call'], ['api.key', 'used', 'Db'], ['api.nowhere', 'undefined', 'Call'], ['api.url', 'used', 'Transition condition,alias'],
    ['connections.db.host', 'used', 'Db'], ['limits', 'used', 'Call,Each'], ['runtime.logDirectory', 'runtime', ''], ['spare', 'unused', '']]);
  assert.deepEqual(rows.get('alias').missing, ['prod']);
  assert.deepEqual(rows.get('limits').values, { dev: '{"max":5}', prod: '{"max":9}' });
  const all = JSON.stringify([...rows.values()]) + JSON.stringify(propertyUsageCsv([...rows.values()], 'dev'));
  assert.ok(!/typed-secret|other-secret/.test(all), 'passwords are never listed');
  // A loop and a transition open themselves, not only their task.
  assert.deepEqual(rows.get('limits').uses.find(use => use.name === 'Each').location, { kind: 'group', taskId: 't', id: 'g1' });
  assert.deepEqual(rows.get('api.url').uses.find(use => use.kind === 'Transition').location, { kind: 'transition', taskId: 't', id: 'e1' });
});

test('a Subtask that only its own loop calls is still reported as unused', () => {
  const value = project();
  value.tasks.push({ id: 'sub', name: 'Sub', kind: 'subtask', activities: [], transitions: [], groups: [{ id: 'g2', name: 'Again', type: 'while', member_activity_ids: [], config: { taskId: 'sub' } }] });
  const [row] = projectReferences(value, { kind: 'task', id: 'sub' });
  assert.equal(locationTask(row.location), 'sub');
  assert.ok(unusedItems(value).some(item => item.name === 'Sub'));
});

test('the palette finds activities by name, group and type, and keeps valid favorites', () => {
  const item = (label, type, operation) => ({ label, type, operation, asset: 'x' });
  const packs = [{ name: 'File', items: [item('Read File', 'file', 'read'), item('File Poller', 'file', 'poll')] }, { name: 'Data', items: [item('Parse JSON', 'json', 'parse_file')] }];
  const names = query => findPaletteItems(packs, query).map(entry => entry.label);
  assert.deepEqual(names('file'), ['Read File', 'File Poller', 'Parse JSON']);
  assert.deepEqual(names(' JSON  parse '), ['Parse JSON']);
  assert.deepEqual(names('nothing'), []); assert.deepEqual(names('  '), []);
  const data = {}, storage = { getItem: key => data[key] ?? null, setItem: (key, value) => { data[key] = value; } };
  saveFavorites([paletteKey(packs[0].items[0])], storage);
  assert.deepEqual(loadFavorites(storage), ['file/read/Read File']);
  for (const key of Object.keys(data)) data[key] = '{broken';
  assert.deepEqual(loadFavorites(storage), []);
  saveFavorites(Array.from({ length: FAVORITE_LIMIT + 5 }, (_value, index) => `a/${index}`), storage);
  assert.equal(loadFavorites(storage).length, FAVORITE_LIMIT);
  assert.doesNotThrow(() => saveFavorites(['x'], { getItem: () => null, setItem: () => { throw new Error('full'); } }));
});

test('the task picture holds every activity, arrow and loop inside its frame', () => {
  const { svg, width, height } = taskPictureSvg({ name: 'A <b> & "c"', activities: [
    { id: 'a', name: 'Read<File>', position: { x: -300, y: 40 }, icon: 'data:image/png;base64,AA' }, { id: 'b', name: 'Write-Orders-To-The-Archive-Folder', position: { x: 200, y: 300 }, icon: '' }],
    transitions: [{ source: 'a', target: 'b', type: 'error', label: 'on <error>', color: 'red"/><script>' }, { source: 'a', target: 'gone' }],
    loops: [{ name: 'Each', kind: 'For Each', x: 150, y: 250, width: 230, height: 165 }] });
  const [left, top, w, h] = /viewBox="([^"]+)"/.exec(svg)[1].split(' ').map(Number);
  assert.deepEqual([w, h], [width, height]);
  assert.ok(left <= -314 && top <= 40 && left + w >= 380 && top + h >= 415);
  assert.equal(svg.match(/marker-end/g).length, 1);
  assert.equal(svg.match(/<image /g).length, 1);
  assert.ok(svg.includes('#c0392b') && !/<script|<b>|<File>|on <error>/.test(svg));
  assert.deepEqual(nameLines('Write-Orders-To-The-Archive-Folder'), ['Write-Orders-To-', 'The-Archive-Folder']);
  assert.deepEqual(nameLines('Short'), ['Short']);
  assert.equal(pictureScale(800, 600), 2);
  const big = pictureScale(40000, 3000);
  assert.ok(40000 * big <= 8192 && 40000 * big * 3000 * big <= 48_000_001);
});
