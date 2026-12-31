// Function suggestions of a mapping field, and the values its Result is calculated from.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
const load = async (...names) => {
  const text = (await Promise.all(names.map(read))).join('\n').replace(/^import .*;$/gm, '').replace(/^export type \{.*$/gm, '');
  const code = ts.transpileModule(text, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);
};
const s = await load('mapper-functions.ts', 'xpath-catalog.ts', 'xpathPalette.ts', 'functionSuggestions.ts');
const p = await load('propertyNames.ts', 'mappingPreview.ts');
const { completeMapping } = await load('mappingCompletion.ts');
const properties = ['directory', 'Region.Name', 'connections.ftp.host'];
const functions = [{ name: 'normalizeLabel', parameters: ['value', 'size'] }, { name: 'stamp', parameters: [] }];
const inserts = (prefix, sources = { properties, functions }) => s.functionSuggestions(prefix, sources).map(option => option.insert);

for (const typed of ['mina', 'MINA', 'Mina', 'getMina', 'GETMINA', 'getmina', 'prop', 'project:getMina', 'ext:getMina', 'x:mina', 'inaPro', 'concat("a", mina', 'concat("a b", getMINA'])
  test(`getMinaProperty is offered for ${typed}`, () => {
    const found = inserts(typed);
    assert.ok(found.includes(`xpath2("project:getMinaProperty('directory')")`), found.join('\n'));
    assert.ok(found.includes(`xpath2("project:getMinaProperty('')")`));
  });

for (const typed of ['xpath', 'XPATH', 'XPath', 'path2', 'XpAtH2'])
  test(`xpath2 is offered for ${typed}`, () => assert.ok(inserts(typed).includes('xpath2("")'), typed));

test('any part of any function name in any case finds it', () => {
  for (const fn of s.mapperFunctionCatalog) {
    const { name } = fn;
    for (const part of [name, name.toUpperCase(), name.toLowerCase(), name.slice(1), name.slice(0, -1), name.slice(Math.floor(name.length / 3))])
      if (part.length > 1 && /[A-Za-z]/.test(part)) assert.ok(s.functionSuggestions(part).some(option => option.label === fn.signature), `${part} → ${name}`);
  }
});

test('names that start with the text come first, then words, then the rest', () => {
  assert.deepEqual(['caseUp', 'upperCase', 'lowercase', 'none'].map(name => s.functionRank(name, 'CASE')), [0, 1, 2, -1]);
  assert.equal(s.functionRank('upper-case', 'case'), 1);
  assert.equal(s.functionRank('upper-case', 'uppercase'), 2);
  assert.equal(s.functionRank('project:getMinaProperty', 'getm'), 0);
  assert.equal(s.functionRank('project:getMinaProperty', 'ext:mina'), 3);
  assert.equal(s.functionRank('trim', ''), -1);
  assert.equal(s.functionRank('trim', '-'), -1);
  const labels = s.functionSuggestions('trim').map(option => option.label);
  assert.ok(labels[0].startsWith('trim('), labels[0]);
  assert.ok(labels.findIndex(label => label.startsWith('splitTrim(')) > 0);
});

test('project functions and properties are offered', () => {
  assert.ok(inserts('label').includes('custom:normalizeLabel($value, $size)'));
  assert.ok(inserts('STAMP').includes('custom:stamp()'));
  assert.ok(inserts('direc').includes('${properties.directory}'));
  assert.ok(inserts('region').includes('${properties.Region.Name}'));
});

test('text, references and numbers get no functions', () => {
  for (const typed of ['', '"mina', "'mina", 'concat("mina', '${mina', '${input.trim', '10', '-', '-2', 'concat(', 'trim '])
    assert.deepEqual(inserts(typed), [], typed);
});

test('inside an XPath expression only XPath functions and property names are offered', () => {
  const inner = inserts('xpath2("mina');
  assert.ok(inner.includes("project:getMinaProperty('directory')"));
  assert.ok(inner.every(insert => !insert.startsWith('xpath') && !insert.includes('$')));
  assert.ok(inserts("xpath2('mina").includes('project:getMinaProperty("directory")'));
  assert.ok(inserts('XPATH2("CASE').includes('upper-case()'));
  assert.deepEqual(inserts("xpath2(\"upper-case('ca"), []);
  assert.ok(!inserts('xpath1("matc').some(insert => insert.startsWith('matches')));
  assert.ok(inserts('concat(xpath1("true()"), trim').some(insert => insert.startsWith('trim(')), 'a finished XPath call is behind the caret');
});

test('the property name of getMinaProperty is completed', () => {
  for (const prefix of [`xpath2("project:getMinaProperty('`, 'xpath2("project:getMinaProperty(\\"', 'xpath2("project:getMinaProperty("', "getMinaProperty('"])
    assert.deepEqual(inserts(prefix), properties, prefix);
  assert.deepEqual(inserts(`xpath2("project:getMinaProperty('REG`), ['Region.Name']);
  assert.equal(completeMapping(`xpath2("project:getMinaProperty('dir`, `')")`, 'directory'), `xpath2("project:getMinaProperty('directory')")`);
  assert.equal(completeMapping('concat(getMina', ', "x")', `xpath2("project:getMinaProperty('directory')")`), `concat(xpath2("project:getMinaProperty('directory')"), "x")`);
});

test('the first argument is selected after a function is inserted', () => {
  const chosen = insert => { const range = s.argumentSelection(insert); return range && [insert.slice(0, range[0]), insert.slice(...range)]; };
  assert.deepEqual(chosen('upperCase($value)'), ['upperCase(', '$value']);
  assert.deepEqual(chosen('custom:normalizeLabel($value, $size)'), ['custom:normalizeLabel(', '$value']);
  assert.deepEqual(chosen('xpath2("")'), ['xpath2("', '']);
  assert.deepEqual(chosen(`xpath2("project:getMinaProperty('')")`), [`xpath2("project:getMinaProperty('`, '']);
  assert.deepEqual(chosen('xpath2("floor()")'), ['xpath2("floor(', '']);
  assert.equal(chosen('uuid'), undefined);
});

test('the source fields a value reads', () => {
  assert.deepEqual(p.sourceReferences({ source: 'concat(${Starter.a}, ${properties.x}, ${input.b}, ${Starter.a})' }), ['Starter.a', 'input.b']);
  assert.deepEqual(p.sourceReferences({ condition: '${vars.n} > 1', source: '${last.id}', whens: [{ source: '${X.y}' }] }).sort(), ['X.y', 'last.id', 'vars.n']);
  assert.deepEqual(p.sourceReferences('xpath2("project:getMinaProperty(\'a\')")'), []);
  assert.deepEqual(p.sourceReferences('xpath2("string(/order/id)")'), ['last']);
});

test('only the properties a value needs are used, and never a password', () => {
  const list = [{ key: 'a', value: '${properties.b}/x' }, { key: 'b', value: 'B' }, { key: 'pw', value: 'secret', data_type: 'password' },
    { key: 'wrap', value: '${properties.pw}' }, { key: 'loop', value: '${properties.loop}' }];
  const names = value => { const r = p.previewProperties(value, list); return [r.used.map(item => item.key), r.secret, r.missing]; };
  assert.deepEqual(names('${properties.a}'), [['a', 'b'], [], []]);
  assert.deepEqual(names('xpath2("project:getMinaProperty("a")")'), [['a', 'b'], [], []]);
  assert.deepEqual(names('${properties.wrap}'), [['wrap'], ['pw'], []]);
  assert.deepEqual(names('${properties.none}'), [[], [], ['none']]);
  assert.deepEqual(names('${properties.loop}'), [['loop'], [], []]);
  assert.ok(!JSON.stringify(p.previewProperties('${properties.wrap}', list)).includes('secret":["secret'));
});

test('typed values become data of the field type', () => {
  assert.equal(p.tryValue('5', 'xs:int'), 5);
  assert.equal(p.tryValue('5', 'string'), '5');
  assert.equal(p.tryValue('12345678901234567890', 'long'), '12345678901234567890');
  assert.equal(p.tryValue('TRUE', 'boolean'), true);
  assert.equal(p.tryValue('true', 'string'), 'true');
  assert.deepEqual(p.tryValue('[1,2]'), [1, 2]);
  assert.equal(p.tryValue('[draft]'), '[draft]');
  assert.equal(p.tryValue(' x '), ' x ');
});

test('typed values are placed where a run has them', () => {
  const plain = values => JSON.parse(JSON.stringify(p.tryDocument(values.map(([path, text, type]) => ({ path, text, type })))));
  assert.deepEqual(plain([['Starter.a.b', 'x'], ['input.n', '4', 'int'], ['last', '<a/>'], ['vars.v', 'y']]),
    { activities: { Starter: { output: { a: { b: 'x' } } } }, input: { n: 4 }, last: '<a/>', vars: { v: 'y' } });
  assert.deepEqual(plain([['X.rows[2].q', '3', 'int']]), { activities: { X: { output: { rows: [null, { q: 3 }] } } } });
  assert.deepEqual(plain([['input.a.b', 'own'], ['input.a', '{"b":"whole","c":1}']]), { input: { a: { b: 'own', c: 1 } } });
  assert.deepEqual(plain([['activities.id1.output.k', 'v']]), { activities: { id1: { output: { k: 'v' } } } });
  p.tryDocument([{ path: '__proto__.polluted', text: 'yes' }]);
  assert.equal({}.polluted, undefined);
});

test('the last run starts the values of the task input', () => {
  const input = { a: { b: 5 }, rows: [{ q: 'first' }, { q: 'end' }], empty: null };
  assert.equal(p.lastRunText('input.a.b', input, ['input', 'Starter']), '5');
  assert.equal(p.lastRunText('Starter.rows[1].q', input, ['input', 'Starter']), 'first');
  assert.equal(p.lastRunText('Starter.rows[-1].q', input, ['input', 'Starter']), 'end');
  assert.equal(p.lastRunText('Starter.a', input, ['input', 'Starter']), '{"b":5}');
  for (const path of ['Other.a', 'input.missing.x', 'input.empty', 'input.toString']) assert.equal(p.lastRunText(path, input, ['input']), '', path);
  assert.equal(p.lastRunText('input.a', undefined, ['input']), '');
});

test('an argument still to fill in is found outside quotes only', () => {
  assert.equal(p.openPlaceholder('upperCase($value)'), '$value');
  assert.equal(p.openPlaceholder('concat("$value", ${input.a})'), '');
});

test('the result line says what kind of value it is', () => {
  assert.deepEqual(p.previewText('/data'), { text: '/data', kind: 'text' });
  assert.deepEqual(p.previewText(''), { text: '(empty)', kind: 'empty text' });
  assert.deepEqual(p.previewText(5), { text: '5', kind: 'number' });
  assert.deepEqual(p.previewText(false), { text: 'false', kind: 'true/false' });
  assert.equal(p.previewText([1, 2]).kind, 'list of 2');
  assert.equal(p.previewText(null).text, 'null');
});

test('the assistant calculates by itself and shows the mapping separately', async () => {
  const source = await read('MappingAssist.tsx');
  assert.match(source, /setTimeout\(\(\) => void evaluate\(url, evaluationKey\), 300\)/);
  assert.match(source, /preview\.key === evaluationKey/, 'an older answer is never shown for newer text');
  assert.match(source, /<small>Mapping<\/small><code>\{outcome\.expression\}/);
});
