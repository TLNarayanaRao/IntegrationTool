import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { createRequire } from 'node:module';
import ts from 'typescript';

// Loads real source modules together with the modules they import from the src folder.
const require = createRequire(import.meta.url), cache = new Map();
const load = name => {
  if (cache.has(name)) return cache.get(name).exports;
  const file = ['.ts', '.tsx'].map(end => new URL(`../src/${name}${end}`, import.meta.url)).find(url => fs.existsSync(url));
  const module = { exports: {} };
  cache.set(name, module);
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText;
  new Function('require', 'module', 'exports', code)(id => id.startsWith('./') ? load(id.slice(2)) : require(id), module, module.exports);
  return module.exports;
};
const { loopSummary, loopSetupProblem, loopWiringProblems, canJoinLoop, loopFrames, loopsForDrop, moveIntoLoops, leaveLoop } = load('loopCanvas');
const { arrowProblem, transitionEndProblem, idleTransitions } = load('canvasWires');
const { insertNextStep } = load('stepInsertion');
const loop = (id, type, members, more = {}) => ({ id, name: id, type, config: {}, member_activity_ids: members, parent_group_id: null, position: { x: 0, y: 0 }, ...more });
const act = (id, type = 'log', x = 0, y = 0) => ({ id, name: id, type, position: { x, y } });
const edge = (source, target, type = 'success') => ({ id: `${source}-${target}`, source, target, type });

test('nothing follows End and nothing runs before the first activity', () => {
  const activities = [act('Start', 'start'), act('A'), act('End', 'end'), act('Catch', 'catch'), act('Reply', 'http_response')];
  assert.match(arrowProblem([], activities, 'End', 'A'), /End is the last activity/);
  assert.match(arrowProblem([], activities, 'A', 'Start'), /Start is the first activity/);
  assert.match(arrowProblem([], activities, 'A', 'Catch'), /Catch activity/);
  assert.equal(arrowProblem([], activities, 'Start', 'A'), '');
  assert.equal(arrowProblem([], activities, 'A', 'End'), '');
  assert.equal(arrowProblem([], activities, 'Reply', 'End'), '', 'End may follow a response');
  assert.match(arrowProblem([], [act('Timer', 'timer'), act('A')], 'A', 'Timer', 'Timer'), /Timer is the first activity/);
});

test('an arrow cannot be moved to leave End or to reach Start', () => {
  const activities = [act('Start', 'start'), act('A'), act('B'), act('End', 'end')];
  const edges = [edge('Start', 'A'), edge('A', 'B'), edge('B', 'End')];
  assert.match(transitionEndProblem(edges, activities, 'A-B', 'source', 'End'), /last activity/);
  assert.match(transitionEndProblem(edges, activities, 'A-B', 'target', 'Start'), /first activity/);
});

test('an arrow after End in an old project is explained', () => {
  const activities = [act('Start', 'start'), act('End', 'end'), act('A')];
  assert.match(idleTransitions([edge('Start', 'End'), edge('End', 'A')], activities).get('End-A'), /The task ends at End/);
});

test('a loop says what it repeats', () => {
  const cases = [['for_each', { source: '${Read.rows}', currentElementName: 'row' }, 'each row in ${Read.rows}'], ['for_each', { start: 1, end: 5 }, 'from 1 to 5'],
    ['for_each', { source: '${a}', batchSize: 10 }, 'batches of 10 in ${a}'], ['while', { condition: '${x} < 3' }, 'while ${x} < 3'], ['repeat', { count: 3 }, '3 times'],
    ['repeat', { condition: '${done}' }, 'until ${done}'], ['if', { condition: '' }, ''], ['scope', {}, '']];
  for (const [type, config, expected] of cases) assert.equal(loopSummary({ type, config }) || '', expected, type);
});

test('a missing setting is named and a complete loop has none', () => {
  assert.match(loopSetupProblem({ type: 'while', config: {} }), /condition/);
  assert.match(loopSetupProblem({ type: 'iterate', config: {} }), /collection/);
  assert.match(loopSetupProblem({ type: 'for_each', config: { iterationMode: 'range', start: 1, end: '' } }), /counters/);
  assert.match(loopSetupProblem({ type: 'transaction_jdbc', config: {} }), /JDBC/);
  assert.equal(loopSetupProblem({ type: 'transaction_jdbc', config: {} }, true), '');
  assert.equal(loopSetupProblem({ type: 'repeat', config: { count: 2 } }), '');
  assert.equal(loopSetupProblem({ type: 'scope', config: {} }), '');
});

test('parallel loops inside a transaction or with a response are refused before a run', () => {
  const activities = [act('S', 'start'), act('A'), act('R', 'http_response'), act('E', 'end')];
  const outer = loop('Tx', 'critical_section', []), inner = loop('Par', 'parallel_for_each', ['A'], { parent_group_id: 'Tx' });
  const edges = [edge('S', 'A'), edge('A', 'E')];
  assert(loopWiringProblems(inner, [outer, inner], new Set(['A']), edges, activities).some(text => /cannot run in parallel inside Tx/.test(text)));
  assert.deepEqual(loopWiringProblems({ ...inner, type: 'for_each' }, [outer, inner], new Set(['A']), edges, activities), []);
  const reply = loop('Par', 'parallel_for_each', ['R']);
  assert(loopWiringProblems(reply, [reply], new Set(['R']), [edge('S', 'R'), edge('R', 'E')], activities).some(text => /HTTP response/.test(text)));
});

test('an activity dropped inside a frame joins the innermost loop; Start, End and Catch never do', () => {
  const loops = [loop('Out', 'for_each', ['A']), loop('In', 'while', ['B'], { parent_group_id: 'Out' })];
  const boxes = { Out: { x: 0, y: 0, width: 600, height: 300 }, In: { x: 300, y: 50, width: 200, height: 200 } };
  const depth = id => id === 'In' ? 1 : 0;
  assert.deepEqual(loopsForDrop(loops, boxes, depth, [act('N', 'log', 340, 100)]), { N: 'In' });
  assert.deepEqual(loopsForDrop(loops, boxes, depth, [act('N', 'log', 50, 100)]), { N: 'Out' });
  assert.deepEqual(loopsForDrop(loops, boxes, depth, [act('N', 'log', 900, 100)]), {});
  assert.deepEqual(loopsForDrop(loops, boxes, depth, [act('B', 'log', 50, 100)]), {}, 'moving inside the outer loop does not take it out of the inner one');
  assert.deepEqual(loopsForDrop(loops, boxes, depth, [act('A', 'log', 340, 100)]), { A: 'In' });
  assert.deepEqual(moveIntoLoops(loops, { A: 'In' }).map(item => item.member_activity_ids), [[], ['B', 'A']]);
  assert.deepEqual(['start', 'end', 'catch', 'http_response'].filter(type => canJoinLoop(type)), []);
  assert.equal(canJoinLoop('timer', true), false);
});

test('the frame of a loop encloses the loops inside it', () => {
  const loops = [loop('Out', 'for_each', ['A']), loop('In', 'while', ['B'], { parent_group_id: 'Out' }), loop('New', 'scope', [], { position: { x: 5, y: 6 } })];
  const layout = new Map([['Out', { inner: 1, members: new Set(['A', 'B']) }], ['In', { inner: 0, members: new Set(['B']) }], ['New', { inner: 0, members: new Set() }]]);
  const { Out, In, New } = loopFrames(loops, layout, { A: act('A', 'log', 100, 100), B: act('B', 'log', 300, 100) });
  assert(Out.x < In.x && Out.y + 24 <= In.y, 'the title bars are apart');
  assert(Out.x + Out.width > In.x + In.width && Out.y + Out.height > In.y + In.height);
  assert.deepEqual(New, { x: 5, y: 6, width: 420, height: 220 });
});

test('an activity leaves one loop at a time', () => {
  const loops = [loop('Out', 'for_each', ['A']), loop('In', 'while', ['B', 'C'], { parent_group_id: 'Out' })];
  const once = leaveLoop(loops, 'B');
  assert.deepEqual(once.map(item => item.member_activity_ids), [['A', 'B'], ['C']]);
  assert.deepEqual(leaveLoop(once, 'B').map(item => item.member_activity_ids), [['A'], ['C']]);
  assert.deepEqual(loops[1].member_activity_ids, ['B', 'C'], 'the saved loop is not changed in place');
});

test('+ on the last activity of a loop adds inside it, + before a loop stays outside', () => {
  const task = { activities: [act('S', 'start'), act('A', 'log', 200), act('E', 'end', 400)], transitions: [edge('S', 'A'), edge('A', 'E')], groups: [loop('L', 'for_each', ['A'])] };
  const last = insertNextStep(task, 'A', act('N', 'log', 300), 'new');
  assert.deepEqual(last.transitions.map(item => `${item.source}>${item.target}`).sort(), ['A>N', 'N>E', 'S>A']);
  assert.deepEqual(last.groups[0].member_activity_ids, ['A', 'N']);
  const before = insertNextStep(task, 'S', act('N', 'log', 100), 'new');
  assert.deepEqual(before.transitions.map(item => `${item.source}>${item.target}`).sort(), ['A>E', 'N>A', 'S>N']);
  assert.deepEqual(before.groups[0].member_activity_ids, ['A']);
});
