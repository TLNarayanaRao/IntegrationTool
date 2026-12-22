import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = path => readFile(new URL(path, import.meta.url), 'utf8');
const source = await read('../src/installedGroups.ts');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const groups = await import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));

const paletteNames = async () => {
  const main = await read('../src/main.tsx');
  const block = main.slice(main.indexOf('const packs:'), main.indexOf('const installedGroupNames'));
  return [...block.matchAll(/^ {4}name: "([^"]+)",$/gm)].map(match => match[1]);
};

test('setup offers every transport group and nothing else', async () => {
  const installer = await read('../build/installer-groups.nsh');
  const offered = [...installer.matchAll(/^\s*!insertmacro \$\{MACRO\} (\d+) ([a-z]+) "([^"]+)" "[^"]+"$/gm)];
  assert.deepEqual(offered.map(match => Number(match[1])), offered.map((_, index) => index + 1), 'installer indexes run 1..n');
  assert.equal(new Set(offered.map(match => match[2])).size, offered.length, 'installer ids are unique');
  assert.deepEqual(offered.map(match => match[3]), [...groups.TRANSPORT_PALETTE_GROUPS]);
  // Every palette group is either a selectable transport or always installed.
  const palette = await paletteNames();
  assert.deepEqual([...palette].sort(), [...groups.CORE_PALETTE_GROUPS, ...groups.TRANSPORT_PALETTE_GROUPS].sort());
  for (const name of groups.JAVA_TRANSPORT_GROUPS) assert.ok(groups.TRANSPORT_PALETTE_GROUPS.includes(name), name);
  for (const id of ['ems', 'jms', 'jboss', 'sap', 'jdbc']) assert.match(installer, new RegExp(`MinaGroupOn_${id} == 0`), `Java is kept for ${id}`);
  // Eight rows per column, two columns.
  assert.match(installer, /_MINA_COL \$\{_MINA_I\} \/ 8/);
  assert.ok(offered.length <= 16, 'more than 16 transports need a taller installer page');
});

test('the palette hides transports, and the Java Activity without a Java transport', () => {
  const packs = [
    { name: 'Starters & Tasks', items: [{ type: 'start' }] },
    { name: 'General', items: [{ type: 'log', operation: 'write' }, { type: 'java', operation: 'invoke' }] },
    { name: 'Kafka', items: [{ type: 'kafka', operation: 'send' }] },
    { name: 'JDBC', items: [{ type: 'jdbc', operation: 'query' }] },
    { name: 'A future group', items: [{ type: 'future', operation: 'run' }] },
  ];
  assert.equal(groups.installedPacks(packs, null), packs);
  const withJdbc = groups.installedPaletteGroups(['JDBC']);
  const visible = groups.installedPacks(packs, withJdbc);
  assert.deepEqual(visible.map(pack => pack.name), ['Starters & Tasks', 'General', 'JDBC', 'A future group']);
  assert.deepEqual(visible[1].items.map(item => item.type), ['log', 'java'], 'JDBC keeps the Java runtime');
  assert.equal(groups.missingActivityGroup(packs, withJdbc, 'kafka', 'send'), 'Kafka');
  assert.equal(groups.missingActivityGroup(packs, withJdbc, 'jdbc', 'query'), null);
  assert.equal(groups.missingActivityGroup(packs, withJdbc, 'java', 'invoke'), null);
  assert.equal(groups.missingActivityGroup(packs, withJdbc, 'log', 'write'), null);
  assert.equal(groups.missingActivityGroup(packs, null, 'kafka', 'send'), null);
  const kafkaOnly = groups.installedPaletteGroups(['Kafka']);
  assert.deepEqual(groups.installedPacks(packs, kafkaOnly).find(pack => pack.name === 'General').items.map(item => item.type), ['log']);
  assert.match(groups.missingActivityGroup(packs, kafkaOnly, 'java', 'invoke'), /Java-based transport/);
  assert.equal(groups.installedPaletteGroups('not a list'), null);
});
