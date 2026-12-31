import assert from 'node:assert/strict';
import { readdir, readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = path => readFile(new URL(`../src/${path}`, import.meta.url), 'utf8');
const url = async (path, replace = text => text) => 'data:text/javascript;base64,' + Buffer.from(ts.transpileModule(replace(await read(path)),
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString('base64');

const step = (id, x, y = 150) => ({ id, position: { x, y } });
const edge = (source, target, type = 'success', more = {}) => ({ id: `${source}-${target}`, source, target, type, ...more });
const links = task => task.transitions.map(item => `${item.source}>${item.target}${item.type === 'success' ? '' : `:${item.type}`}`);

test('a step added with + runs between the activity and its next step', async () => {
  const { insertNextStep } = await import(await url('stepInsertion.ts'));
  const task = { activities: [step('start', 70), step('end', 350), step('after', 510)],
    transitions: [edge('start', 'end'), edge('start', 'catch', 'error'), edge('end', 'after')] };
  const before = structuredClone(task);
  const result = insertNextStep(task, 'start', step('log', 240), 'new');
  assert.deepEqual(links(result), ['start>log', 'log>end', 'start>catch:error', 'end>after']);
  assert.deepEqual(result.activities.map(item => [item.id, item.position.x]), [['start', 70], ['end', 390], ['after', 550], ['log', 230]]);
  assert.deepEqual(task, before, 'the saved task is not changed in place');
});

test('+ still adds a branch where there is no single plain next step', async () => {
  const { insertNextStep } = await import(await url('stepInsertion.ts'));
  const activities = [step('a', 70), step('b', 350), step('c', 350, 300)];
  const add = (transitions, groups) => insertNextStep({ activities, transitions, groups }, 'a', step('n', 240), 'new');
  assert.equal(add([]), undefined);
  assert.equal(add([edge('a', 'b'), edge('a', 'c')]), undefined);
  assert.equal(add([edge('a', 'b', 'success_condition', { condition: 'true' })]), undefined);
  assert.deepEqual(add([edge('a', 'b')], [{ id: 'loop', member_activity_ids: ['b'] }]).groups[0].member_activity_ids, ['b'], 'before a loop the step stays outside it');
  assert.deepEqual(add([edge('a', 'b')], [{ id: 'loop', member_activity_ids: ['a', 'b'] }]).groups[0].member_activity_ids, ['a', 'b', 'n']);
  assert.ok(insertNextStep({ activities, transitions: [edge('a', 'b'), edge('b', 'a')] }, 'a', step('n', 240), 'new'), 'a cycle ends');
});

test('fields inside an open XML or JSON document are not reported as missing', async () => {
  const { markOpenPaths, validateMapping } = await import(await url('mappingValidation.ts'));
  const paths = ['last', 'last.value', 'last.name', 'last.order', 'last.order.id', 'activities.p.output.value', 'activities.p.output.name'];
  const strict = [...paths];
  markOpenPaths(paths, new Set(['last.value', 'activities.p.output.value']));
  for (const good of ['last.value.@id', 'last.value.lines[0].sku', 'activities.p.output.value.total', 'last.order.id'])
    assert.equal(validateMapping('${' + good + '}', 'string', paths), '', good);
  for (const bad of ['last.name.first', 'last.order.typo', 'last.typo', 'activities.p.output.name.first'])
    assert.match(validateMapping('${' + bad + '}', 'string', paths), /Source field not found/, bad);
  assert.match(validateMapping('${last.value.@id}', 'string', strict), /Source field not found/);
});

test('options the runtime turns on by default are shown as enabled', async () => {
  const { booleanFieldValue } = await import(await url('fieldDefaults.ts'));
  assert.equal(booleanFieldValue('maskSensitive', undefined), true);
  assert.equal(booleanFieldValue('requireExpiration', undefined), true);
  assert.equal(booleanFieldValue('maskSensitive', false), false);
  assert.equal(booleanFieldValue('maskSensitive', 'false'), false);
  assert.equal(booleanFieldValue('prettyPrint', undefined), false);
  assert.equal(booleanFieldValue('prettyPrint', '${properties.pretty}'), true);
  // Each listed option must really default to on in the runtime.
  const source = await read('fieldDefaults.ts');
  const listed = [...source.slice(source.indexOf('['), source.indexOf(']')).matchAll(/"(\w+)"/g)].map(match => match[1]);
  const folder = new URL('../../backend/app/', import.meta.url);
  const backend = (await Promise.all((await readdir(folder)).filter(name => name.endsWith('.py'))
    .map(name => readFile(new URL(name, folder), 'utf8')))).join('\n');
  for (const key of listed) assert.match(backend, new RegExp(`get\\('${key}'(?:, ?True\\)|\\), ?True)`), key);
  // And every checkbox of the editor whose option the runtime always turns on must be listed.
  const editor = await read('ActivityEditor.tsx');
  for (const key of new Set([...editor.matchAll(/f\("(\w+)", "[^"]*", "boolean"/g)].map(match => match[1]))) {
    const reads = [...backend.matchAll(new RegExp(`\\b(?:cfg|config)\\.get\\('${key}'(, ?True)?\\)(, ?True)?`, 'g'))];
    if (reads.length && reads.every(match => match[1] || match[2])) assert.ok(listed.includes(key), `${key} is on by default in the runtime`);
  }
});

test('Run and Debug start from the input used last time', async () => {
  const subtask = await url('subtaskInput.ts');
  const { rememberLaunchInputs } = await import(await url('launchInputs.ts', text => text.replace('./subtaskInput', subtask)));
  const draft = { method: 'json', values: {}, json: '{"id":1}' };
  const run = rememberLaunchInputs({ other: { payload: 'kept' } }, { t: { draft, report: {} } }, [{ mode: 'subtask', taskId: 't', options: { input: { id: 1 } } }]);
  assert.deepEqual(run, { other: { payload: 'kept' }, t: { draft, payload: '{\n  "id": 1\n}' } });
  const debug = rememberLaunchInputs(run, { t: { ...run.t, payload: '{"id":2}' } }, [{ mode: 'debug', taskId: 't', options: { input: { id: 2 } } }]);
  assert.equal(debug.t.draft.json, '{"id":2}');
  assert.deepEqual(rememberLaunchInputs(run, {}, [{ mode: 'run', taskId: 'x', options: {} }]), run);
  assert.doesNotMatch(await read('launchInputs.ts'), /localStorage|sessionStorage|fetch\(/);
});

test('each open project draws its own connection arrowheads', async () => {
  const main = await read('main.tsx');
  assert.match(main, /const canvasId = useId\(\)/);
  assert.match(main, /const markerId = `transition-color-arrow-\$\{canvasId\}-\$\{edgeIndex\}`/);
});

test('the step that failed is marked, until a retry succeeds', async () => {
  const { failedActivities } = await import(await url('runFailures.ts'));
  const log = (id, message, taskId = 'main') => ({ kind: 'activity', taskId, runtimeActivityId: id, message });
  const failure = log('p', 'Activity failed: Orders in 5 ms: x / Parse in 1.044 ms: mismatched tag: line 1');
  const entries = [log('s', 'Activity completed: Orders / Start in 1.0 ms'), log('p', 'Activity started: Orders / Parse'),
    log('p', 'Activity failed: Orders / Parse in 1.044 ms: mismatched tag: line 1, column 14'), { level: 'ERROR', message: 'Job failed' }];
  assert.deepEqual([...failedActivities(entries, 'main')], [['p', 'mismatched tag: line 1, column 14']]);
  assert.equal(failedActivities(entries, 'other').size, 0);
  assert.equal(failedActivities([...entries, log('p', 'Activity completed: Orders / Parse in 1.0 ms')], 'main').size, 0);
  assert.equal(failedActivities([failure], 'main').size, 1);
  assert.match(await read('execution-dock.css'), /\.run-state\[data-status="failed"\] > span/);
});

test('a run marks the steps of its own task, also inside parallel routes', async () => {
  const { executedActivities, executedTransitions } = await import(await url('runFailures.ts'));
  const step = (taskId, id) => ({ kind: 'activity', taskId, runtimeActivityId: id, message: `Activity completed: T / ${id} in 1.0 ms` });
  const move = (taskId, id) => ({ kind: 'trace', taskId, transitionId: id, message: 'Transition selected' });
  const entries = [step('a', 's'), move('a', 's-m'), step('a', 'm'), step('a', 'e'), step('b', 'x')];
  assert.deepEqual([...executedActivities(entries, 'a')], ['s', 'm', 'e']);
  assert.deepEqual([...executedActivities(entries, 'b')], ['x']);
  const flow = (id, type) => ({ id, groups: [{ type, member_activity_ids: ['m'] }],
    transitions: [{ id: 's-m', source: 's', target: 'm' }, { id: 'm-e', source: 'm', target: 'e', type: 'success' }, { id: 'm-x', source: 'm', target: 'x' }] });
  const followed = (id, type) => [...executedTransitions(entries, flow(id, type), executedActivities(entries, id))];
  assert.deepEqual(followed('a', 'parallel_for_each'), ['s-m', 'm-e']);
  assert.deepEqual(followed('a', 'for_each'), ['s-m']);
  assert.deepEqual(followed('b', 'parallel_for_each'), []);
});

test('the execution panel stays open when closing it would hide the only result', async () => {
  const main = await (await import('node:fs/promises')).readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
  assert.match(main, /const unseen = status === "failed" \|\| \(status === "completed" && !!debugState && !debugPaused\.current\);/);
  assert.match(main, /if \(!keepExecutionPanelOpen && !unseen\) \{ setExecutionPanelOpen\(false\)/);
});
