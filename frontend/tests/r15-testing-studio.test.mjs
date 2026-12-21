import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import ts from 'typescript';

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
function load(name) {
  const {outputText} = ts.transpileModule(read(`../src/${name}.ts`), {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}});
  const result = {};
  new Function('exports', 'require', outputText)(result, () => ({}));
  return result;
}
const {volatilePaths, ignorePathError, suiteCoverage, percent} = load('mypyUnitTesting');
const routing = JSON.parse(read('../public/samples/mypyunit-order-routing.json'));

test('volatile field suggestions match the backend detector', () => {
  // Same fixture as backend/tests/test_r15_testing_studio.py::test_detects_timestamps_ids_and_generalises_arrays
  const value = {id: 'SO-1', createdAt: 1, nested: {when: '2026-01-02T03:04:05.123+01:00'},
    rows: [{uuid: 'x', ref: '123e4567-e89b-12d3-a456-426614174000'}, {uuid: 'y'}], orderId: 'SO-1', total: 5};
  assert.deepEqual(volatilePaths(value), ['/createdAt', '/nested/when', '/rows/*/uuid', '/rows/*/ref']);
  assert.deepEqual(volatilePaths({'a/b': {timestamp: 1}}), ['/a~1b/timestamp']);
  assert.deepEqual(volatilePaths([1, 'plain']), []);
  assert.deepEqual(volatilePaths(null), []);
});

test('ignore list validation mirrors the runtime rules', () => {
  assert.equal(ignorePathError(['/a', '/items/*/id', '/a~1b']), '');
  assert.match(ignorePathError(['createdAt']), /JSON Pointer/);
  assert.match(ignorePathError(['/a~2']), /JSON Pointer/);
  assert.match(ignorePathError(Array.from({length: 101}, (_, i) => `/f${i}`)), /100/);
});

const lookup = (task, extra = {}) => ({task, activity: 'Lookup', times: 1, mocked: false, ...extra});
const row = (task, activity, times = 1) => ({task, activity, times, mocked: false});

test('suite coverage reports unexercised activities, error paths and transitions', () => {
  const happy = {case: 1, mode: 'Run', status: 'completed', coverage: [row('Route-Order', 'Start'), lookup('Route-Order'), row('Route-Order', 'Accepted')]};
  let [route] = suiteCoverage(routing.tasks, [happy], ['Route-Order']);
  assert.equal(route.id, 'Route-Order');
  assert.equal(route.activitiesCovered, 3);
  assert.equal(route.activities.length, 4);
  assert.equal(route.errorPaths, 1);
  assert.equal(route.errorPathsCovered, 0);
  assert.deepEqual(route.transitions.map(edge => edge.covered), [true, true, false]);
  assert.equal(route.activities.find(item => item.id === 'Unavailable').runs, 0);
  assert.equal(percent(route.activitiesCovered, route.activities.length), 75);

  const fault = {case: 2, mode: 'Run', status: 'completed', coverage: [row('Route-Order', 'Start'), lookup('Route-Order', {mocked: true}), row('Route-Order', 'Unavailable')]};
  [route] = suiteCoverage(routing.tasks, [happy, fault], ['Route-Order']);
  assert.equal(route.activitiesCovered, 4);
  assert.equal(route.errorPathsCovered, 1);
  assert.equal(route.transitionsCovered, 3);
  assert.deepEqual(route.activities.find(item => item.id === 'Lookup').cases, [1, 2]);
  assert.equal(route.activities.find(item => item.id === 'Lookup').mocked, false, 'mocked only when every run was mocked');
});

test('traced results make transition coverage exact', () => {
  // Both ends ran, but the trace shows Lookup succeeded, so the error route was not exercised.
  const odd = {case: 1, mode: 'Run', status: 'completed',
    coverage: [row('Route-Order', 'Start'), lookup('Route-Order'), row('Route-Order', 'Accepted'), row('Route-Order', 'Unavailable')],
    trace: [{task: 'Route-Order', activity: 'Lookup', attempt: 1, outcome: 'success'}]};
  const [route] = suiteCoverage(routing.tasks, [odd], ['Route-Order']);
  const error = route.transitions.find(edge => edge.type === 'error');
  const success = route.transitions.find(edge => edge.source === 'Lookup' && edge.type === 'success');
  assert.deepEqual([error.covered, success.covered, success.exact], [false, true, true]);
});

test('coverage includes only focused or observed editable tasks', () => {
  assert.deepEqual(suiteCoverage(routing.tasks, [], []), []);
  assert.deepEqual(suiteCoverage(routing.tasks, [], ['Retry-Lookup']).map(task => task.id), ['Retry-Lookup']);
  const library = [{...routing.tasks[0], library_origin: {}}];
  assert.deepEqual(suiteCoverage(library, [], ['Route-Order']), []);
});

test('Record & generate tools are lazy-loaded inside the MYPYUnit modal and wired in Studio', () => {
  const dialog = read('../src/MypyUnitDialog.tsx');
  const main = read('../src/main.tsx');
  const tools = read('../src/MypyUnitTestTools.tsx');
  assert.match(dialog, /import ModalLayer from '\.\/ModalLayer'/);
  assert.match(dialog, /lazy\(\(\) => import\('\.\/MypyUnitTestTools'\)\)/);
  assert.doesNotMatch(dialog, /^import (?!type)[^\n]*MypyUnitTestTools/m, 'only type imports may be static');
  assert.doesNotMatch(main, /^import [^\n]*MypyUnitTestTools/m);
  assert.match(main, /caseTools=\{async \(action, body\)/);
  assert.match(main, /\/mypyunit\/\$\{action\}/);
  assert.match(main, /lastRun=\{lastStudioRun\.current\}/);
  // Recording needs explicit consent because connectors run live.
  assert.match(tools, /confirmLive: true/);
  assert.match(tools, /disabled=\{!!busy \|\| !confirmed/);
  for (const label of ['Task', 'Case name', 'Task input (JSON object)']) assert.ok(tools.includes(`>${label}<`) || tools.includes(`<label>${label}`), label);
});

test('visual editor edits ignored fields and tracing, and drops ignores with the exact output', () => {
  const editor = read('../src/MypyUnitSuiteEditor.tsx');
  assert.match(editor, /without\(row, 'expected', 'ignorePaths'\)/);
  assert.match(editor, /Suggest timestamps and IDs/);
  assert.match(editor, /Trace invocations \(exact coverage\)/);
});
