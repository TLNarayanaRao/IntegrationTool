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

test('connections and samples of left-out transports are hidden', () => {
  const installed = new Set(['JMS', 'Kafka']);
  assert.equal(groups.connectionInstalled('trading_partner', installed), false);
  assert.equal(groups.connectionInstalled('snowflake', installed), false);
  assert.equal(groups.connectionInstalled('jms', installed), true);
  assert.equal(groups.connectionInstalled('jms', new Set(['JBoss MQ'])), true, 'JBoss MQ needs a JMS connection');
  assert.equal(groups.connectionInstalled('http', installed), true, 'HTTP is always installed');
  assert.equal(groups.connectionInstalled('trading_partner', null), true, 'no setup choice: everything');
  const packs = [
    { name: 'General', items: [{ type: 'log', label: 'Log' }] },
    { name: 'Trading Partners', items: [{ type: 'basic', operation: 'edi_parse', label: 'Parse and Validate EDI' }] },
    { name: 'Kafka', items: [{ type: 'kafka', operation: 'send', label: 'Kafka Send Message' }] },
  ];
  assert.equal(groups.sampleInstalled(['Parse and Validate EDI', 'Log'], packs, installed), false);
  assert.equal(groups.sampleInstalled(['Kafka Send Message', 'Log', 'Something else'], packs, installed), true);
  assert.equal(groups.sampleInstalled(['Parse and Validate EDI'], packs, null), true);
});

test('a JBoss MQ activity needs the JBoss MQ group, a JMS activity the JMS group', () => {
  const packs = [
    { name: 'JMS', items: [{ type: 'jms', operation: 'send_message' }] },
    { name: 'JBoss MQ', items: [{ type: 'jms', operation: 'send_message', variant: 'jboss' }] },
  ];
  assert.equal(groups.missingActivityGroup(packs, new Set(['JMS']), 'jms', 'send_message', 'jboss'), 'JBoss MQ');
  assert.equal(groups.missingActivityGroup(packs, new Set(['JBoss MQ']), 'jms', 'send_message'), 'JMS');
  assert.equal(groups.missingActivityGroup(packs, new Set(['JBoss MQ']), 'jms', 'send_message', 'jboss'), null);
});

test('setup records each checkbox click, so Back keeps the choice', async () => {
  const installer = await read('../build/installer-groups.nsh');
  assert.match(installer, /\$\{NSD_OnClick\} \$MinaGroupBox_\$\{ID\} MinaGroupClicked/);
  assert.match(installer, /Function MinaGroupClicked\s+Pop \$0[^\n]*\s+!insertmacro MinaPaletteGroups MinaReadGroupBox\s+FunctionEnd/);
});
