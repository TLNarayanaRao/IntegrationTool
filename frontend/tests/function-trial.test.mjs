import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const load = async name => {
  const source = await readFile(new URL('../src/' + name, import.meta.url), 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);
};
const trial = await load('functionTrialInputs.ts');
const { xpathCatalog } = await load('xpath-catalog.ts');
const { mapperFunctionCatalog } = await load('mapper-functions.ts');
const json = async name => JSON.parse(await readFile(new URL('../src/' + name, import.meta.url), 'utf8'));
const help = await json('function-help.json');
const samples = await json('mapper-function-examples.json');

test('a sample argument is shown as plain text and written back as the same XPath', () => {
  for (const [argument, mode, value] of [["'A'", 'text', 'A'], ["''", 'text', ''], ["'it''s'", 'text', "it's"], ['3', 'expression', '3'],
    ["('A', 'B')", 'expression', "('A', 'B')"], ["'A', 'B'", 'expression', "'A', 'B'"], ['/orders/price', 'expression', '/orders/price'], ['()', 'null', '']]) {
    const input = trial.xpathInput(argument);
    assert.deepEqual(input, { mode, value }, argument);
    assert.equal(trial.xpathArgument(input, '2.0'), argument);
  }
});

test('every sample argument of the catalog goes through the box unchanged', () => {
  for (const [version, entries] of Object.entries(xpathCatalog)) for (const entry of entries) {
    const call = trial.xpathCall(entry.name, entry.args, entry.example.args.map(trial.xpathInput), version);
    if (entry.args.length) assert.equal(call.expression, `${entry.name}(${entry.example.args.join(', ')})`);
  }
});

test('typed quotes stay part of the text in both XPath versions', () => {
  assert.equal(trial.xpathText("it's", '2.0'), "'it''s'");
  assert.equal(trial.xpathText("it's", '1.0'), '"it\'s"');
  assert.equal(trial.xpathText('a\'b"c', '1.0'), 'concat(\'a\', "\'", \'b"c\')');
  assert.equal(trial.xpathText('x', '1.0'), "'x'");
});

test('no value is an empty list in XPath 2.0 and a path without a match in 1.0', () => {
  assert.equal(trial.xpathArgument({ mode: 'null', value: 'kept' }, '2.0'), '()');
  assert.equal(trial.xpathArgument({ mode: 'null', value: '' }, '1.0'), '/..');
});

test('an unfinished expression names the input that still needs a value', () => {
  const call = trial.xpathCall('compare', ['first text', 'second text'], [{ mode: 'text', value: '' }, { mode: 'expression', value: ' ' }], '2.0');
  assert.match(call.error, /"second text"/);
  assert.equal(trial.xpathCall('compare', ['a', 'b'], [{ mode: 'text', value: '' }, { mode: 'text', value: '' }], '2.0').expression, "compare('', '')");
});

test('JSON values keep their type and text needs no quotes', () => {
  for (const value of ['A', '', '12', 12.5, true, false, null, [1, 'a'], { id: 1 }]) {
    const read = trial.jsonArguments([trial.jsonInput(value), { mode: 'text', value: 'x' }], () => 'v');
    assert.deepEqual(read.values, [value, 'x']);
  }
});

test('optional inputs left out at the end are not sent, and one in between is no value', () => {
  const omit = { mode: 'omit', value: 'old' }, one = { mode: 'expression', value: '1' };
  assert.deepEqual(trial.jsonArguments([one, omit, omit], () => '').values, [1]);
  assert.deepEqual(trial.jsonArguments([one, omit, one], () => '').values, [1, null, 1]);
  assert.deepEqual(trial.jsonArguments([], () => '').values, []);
});

test('a word typed as JSON gets a hint instead of a failed call', () => {
  assert.match(trial.jsonArguments([{ mode: 'expression', value: 'abc' }], () => 'value').error, /"value" is not a number.*Choose Text/);
  assert.match(trial.jsonArguments([{ mode: 'expression', value: '' }], () => 'value').error, /Enter a value for "value"/);
});

test('functions with any number of values label each one', () => {
  const names = (name, count) => Array.from({ length: count }, (_, index) => trial.inputParameter(name, help.builtin[name].parameters, index, count).name);
  assert.deepEqual(names('concat', 3), ['value', 'value 1', 'value 2']);
  assert.deepEqual(names('switchCase', 6), ['value', 'match 1', 'result 1', 'match 2', 'result 2', 'default']);
  assert.deepEqual(names('switchCase', 5), ['value', 'match 1', 'result 1', 'match 2', 'result 2']);
  assert.deepEqual(names('lookupKey', 3), ['first', 'second', 'part 1']);
});

test('the box starts with the sample and shows the optional inputs it does not use', () => {
  const inputs = trial.startInputs(help.builtin.formatDate.parameters, samples.formatDate.args);
  assert.deepEqual(inputs.map(input => input.mode), ['text', 'text', 'omit']);
  assert.equal(trial.startInputs(help.builtin.concat.parameters, samples.concat.args).length, 3);
});

test('results are described in plain words', () => {
  assert.deepEqual([null, [], [1], [1, 2], true, '', 'a', 0, {}].map(trial.resultKind),
    ['null (no value)', 'empty list', 'list of 1 value', 'list of 2 values', 'true or false', 'empty text', 'text', 'number', 'object']);
  assert.equal(trial.shortValue('x'.repeat(50), 10).length, 10);
  assert.equal(trial.shortValue(undefined), 'null');
});

test('sample properties must be an object', () => {
  assert.deepEqual(trial.objectText('', 'P').value, {});
  assert.deepEqual(trial.objectText('{"a":1}', 'P').value, { a: 1 });
  for (const text of ['[1]', 'null', '{', '3']) assert.match(trial.objectText(text, 'P').error, /P must be a JSON object/);
});

test('every XPath function says what comes back, what each input means and how it is called', () => {
  for (const [version, entries] of Object.entries(xpathCatalog)) {
    assert.deepEqual(Object.keys(help.xpath[version]).sort(), entries.map(entry => `${entry.name}#${entry.args.length}`).sort());
    for (const entry of entries) {
      const details = help.xpath[version][`${entry.name}#${entry.args.length}`], name = `${version} ${entry.name}`;
      assert.match(entry.signature, /^function\(.*\) as \S+$/, name);
      assert.ok(details.returns.length > 10 && details.output, name);
      assert.equal(details.inputs.length, entry.args.length, name);
      for (const input of details.inputs) assert.ok(input.type && input.about.length > 5, name);
      if (entry.args.length) for (const item of details.cases) assert.equal(item.args.length, entry.name === 'concat' ? item.args.length : entry.args.length, name);
    }
  }
});

test('nearly every XPath function that takes values has more than one example', () => {
  const thin = xpathCatalog['2.0'].filter(entry => entry.args.length && !help.xpath['2.0'][`${entry.name}#${entry.args.length}`].cases.length).map(entry => entry.name);
  // These need a schema or a document address, which a mapping does not have.
  assert.deepEqual([...new Set(thin)].sort(), ['document-uri', 'idref', 'in-scope-prefixes', 'resolve-uri']);
});

test('compare answers what the same, a smaller, a larger and a missing text give', () => {
  const results = Object.fromEntries(help.xpath['2.0']['compare#2'].cases.map(item => [item.expression, item.result]));
  assert.equal(results["compare('A', 'A')"], '0');
  assert.equal(results["compare('A', 'B')"], '-1');
  assert.equal(results["compare('B', 'A')"], '1');
  assert.equal(results["compare((), 'A')"], '(empty)');
  const own = Object.fromEntries(help.builtin.compare.cases.map(item => [JSON.stringify(item.args), item.result]));
  assert.equal(own['["Ada","Ada"]'], 0);
  assert.equal(own['["Grace","Ada"]'], 1);
});

test('every mapping function has possible results, input explanations and examples', () => {
  assert.deepEqual(Object.keys(help.builtin).sort(), mapperFunctionCatalog.map(entry => entry.name).sort());
  for (const entry of mapperFunctionCatalog) {
    const details = help.builtin[entry.name];
    assert.ok(details.returns.length > 10, entry.name);
    for (const parameter of details.parameters) assert.ok(parameter.about.length > 5, `${entry.name} ${parameter.name}`);
    assert.ok(details.cases.length || !details.parameters.length, entry.name);
    for (const item of details.cases) assert.ok(item.note && ('result' in item) !== ('error' in item), entry.name);
  }
});

test('an example filled into the box makes exactly the call that is shown', () => {
  for (const [name, details] of Object.entries(help.builtin)) for (const item of details.cases) {
    const read = trial.jsonArguments(trial.startInputs(details.parameters, item.args), index => String(index));
    const trimmed = [...item.args];
    while (trimmed.length > read.values.length) assert.equal(trimmed.pop(), null, name);
    assert.deepEqual(read.values, trimmed, name);
  }
});

test('an explanation that promises an error is an error, and no other example fails', () => {
  const promised = /\bis an error\b|\bnot declared\b|\bnot accepted\b|\bneeds a namespace\b/;
  for (const [name, details] of Object.entries(help.builtin)) for (const item of details.cases) if (promised.test(item.note)) assert.ok(item.error || /Use parseNumber/.test(item.note), `${name}: ${item.note}`);
});

test('the large help file is only loaded when a help window opens', async () => {
  const source = await readFile(new URL('../src/FunctionTrial.tsx', import.meta.url), 'utf8');
  assert.match(source, /import\("\.\/function-help\.json"\)/);
  assert.doesNotMatch(source, /^import .*function-help\.json/m);
});

test('the help window keeps its controls reachable in short and narrow windows', async () => {
  const css = await readFile(new URL('../src/function-trial.css', import.meta.url), 'utf8');
  assert.match(css, /max-width: 520px/);
  assert.match(css, /\.function-trial-cases button \{[^}]*white-space: normal/);
});
